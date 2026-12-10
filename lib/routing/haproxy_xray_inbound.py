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
import tempfile
from typing import Any, Callable
import uuid as uuidlib

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "lib"))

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


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _api_call(panel: dict[str, Any], method: str, path: str,
              body: dict[str, Any] | None = None,
              api_call_fn: Callable | None = None) -> Any:
    if api_call_fn is not None:
        if body is None:
            return api_call_fn(panel, method, path)
        return api_call_fn(panel, method, path, body)
    if body is None:
        return remnawave_api.api_call(panel, method, path)
    return remnawave_api.api_call(panel, method, path, body)


def _load_panel(api_state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
                api_call_fn: Callable | None = None) -> dict[str, Any]:
    """Load the shared API credentials; lifecycle state is stored separately."""
    panel = remnawave_api.get_managed_config(
        api_state_file, consumers=("config-profiles",), api_call_fn=api_call_fn
    )
    if not isinstance(panel, dict) or not panel.get("token"):
        raise InboundError(
            "Shared Remnawave Config Profile API credentials are not configured; "
            "open Manage server → API and configure the shared API token first"
        )
    return panel


def _validate_uuid(value: str) -> str:
    if not isinstance(value, str) or not _UUID_RE.fullmatch(value):
        raise InboundError("Panel returned an invalid Config Profile UUID")
    canonical = str(uuidlib.UUID(value))
    if canonical != value.lower():
        raise InboundError("Panel returned a non-canonical Config Profile UUID")
    return canonical


def list_profiles(panel: dict[str, Any], api_call_fn: Callable | None = None) -> list[dict[str, str]]:
    response = _api_call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn)
    items = response.get("configProfiles") if isinstance(response, dict) else None
    if not isinstance(items, list):
        raise InboundError("Panel Config Profile list is incompatible; expected response.configProfiles")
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
        raise InboundError("Panel returned an invalid Config Profile object")
    if result.get("uuid") != profile_uuid or result.get("name") != profile_name:
        raise InboundError("Config Profile UUID/name changed after discovery")
    if not isinstance(result.get("config"), dict):
        raise InboundError("Config Profile has no Xray config object")
    return result


def discover_profile(panel: dict[str, Any], profile_name: str,
                     api_call_fn: Callable | None = None) -> tuple[str, str]:
    matches = [item for item in list_profiles(panel, api_call_fn) if item["name"] == profile_name]
    if len(matches) != 1:
        raise InboundError(
            f"Config Profile {profile_name!r} matched {len(matches)} profiles; expected exactly one"
        )
    return matches[0]["uuid"], matches[0]["name"]


def select_profile(panel: dict[str, Any], profile_uuid: str | None = None,
                   input_fn: Callable[[str], str] = input,
                   api_call_fn: Callable | None = None) -> tuple[str, str]:
    profiles = list_profiles(panel, api_call_fn)
    if profile_uuid:
        selected = [item for item in profiles if item["uuid"] == _validate_uuid(profile_uuid)]
        if len(selected) != 1:
            raise InboundError("Requested Config Profile UUID was not present in the current Panel list")
        return selected[0]["uuid"], selected[0]["name"]
    if not profiles:
        raise InboundError("Panel returned no Config Profiles")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Select a Config Profile in a TTY or pass --profile-uuid")
    print("CONFIG PROFILES")
    for index, item in enumerate(profiles, 1):
        print(f"  {index}. {item['name']}")
    raw = input_fn("Select profile number: ").strip()
    if not raw.isdigit() or not 1 <= int(raw) <= len(profiles):
        raise InboundError("Invalid Config Profile selection")
    item = profiles[int(raw) - 1]
    return item["uuid"], item["name"]


def _inbounds(config: dict[str, Any]) -> list[dict[str, Any]]:
    items = config.get("inbounds")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise InboundError("Config Profile config.inbounds must be an array of objects")
    return items


def _one_by_tag(inbounds: list[dict[str, Any]], tag: str) -> dict[str, Any]:
    matches = [item for item in inbounds if item.get("tag") == tag]
    if len(matches) != 1:
        raise InboundError(f"Source inbound tag {tag!r} matched {len(matches)} entries; expected exactly one")
    return matches[0]


def _validate_source(source: dict[str, Any], source_tag: str, public_port: int) -> None:
    if source.get("tag") != source_tag:
        raise InboundError("Source inbound tag changed during validation")
    if source.get("port") != public_port:
        raise InboundError(f"Source inbound {source_tag!r} must use public port {public_port}")
    protocol = source.get("protocol")
    if protocol != "vless":
        raise InboundError("Source inbound must use VLESS")
    stream = source.get("streamSettings")
    if not isinstance(stream, dict):
        raise InboundError("Source inbound has no streamSettings object")
    if stream.get("network") not in ("tcp", "raw"):
        raise InboundError("Source inbound must use TCP (network=tcp/raw)")
    if stream.get("security") != "reality":
        raise InboundError("Source inbound must use REALITY security")
    reality = stream.get("realitySettings")
    if not isinstance(reality, dict):
        raise InboundError("Source inbound has no REALITY settings")
    if not isinstance(reality.get("privateKey"), str) or not reality["privateKey"].strip():
        raise InboundError("Source inbound has no REALITY privateKey")
    if not isinstance(reality.get("serverNames"), list) or not reality["serverNames"]:
        raise InboundError("Source inbound has no REALITY serverNames")
    if not isinstance(reality.get("shortIds"), list) or not reality["shortIds"]:
        raise InboundError("Source inbound has no REALITY shortIds")
    sockopt = stream.get("sockopt")
    if isinstance(sockopt, dict) and sockopt.get("acceptProxyProtocol") is True:
        raise InboundError("Public source inbound already accepts PROXY protocol; refusing to clone this state")


def build_candidate(config: dict[str, Any], *, source_tag: str = DEFAULT_SOURCE_TAG,
                    target_tag: str = DEFAULT_TARGET_TAG,
                    loopback_host: str = DEFAULT_LOOPBACK_HOST,
                    loopback_port: int = DEFAULT_LOOPBACK_PORT,
                    public_port: int = DEFAULT_PUBLIC_PORT) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Clone the public VLESS/REALITY inbound without changing client credentials."""
    if loopback_host != "127.0.0.1":
        raise InboundError("Dedicated Xray inbound must bind strictly to 127.0.0.1")
    if not (1024 <= loopback_port <= 65535) or loopback_port == public_port:
        raise InboundError("Loopback Xray port must be a valid non-public TCP port")
    original = copy.deepcopy(config)
    candidate = copy.deepcopy(config)
    inbounds = _inbounds(candidate)
    source = _one_by_tag(inbounds, source_tag)
    _validate_source(source, source_tag, public_port)

    target_matches = [item for item in inbounds if item.get("tag") == target_tag]
    port_matches = [item for item in inbounds if item.get("port") == loopback_port]
    if len(target_matches) > 1:
        raise InboundError(f"Target inbound tag {target_tag!r} is duplicated")
    if len(port_matches) > 1:
        raise InboundError(f"Loopback port {loopback_port} is used by multiple inbounds")

    expected = copy.deepcopy(source)
    expected["tag"] = target_tag
    expected["listen"] = loopback_host
    expected["port"] = loopback_port
    stream = expected["streamSettings"]
    sockopt = stream.get("sockopt")
    if sockopt is None:
        sockopt = {}
    if not isinstance(sockopt, dict):
        raise InboundError("Source inbound streamSettings.sockopt must be an object when present")
    sockopt["acceptProxyProtocol"] = True
    stream["sockopt"] = sockopt

    if target_matches:
        if target_matches[0] != expected:
            raise InboundError(
                f"Inbound {target_tag!r} already exists but differs from the managed loopback/PROXY candidate; "
                "manual review is required"
            )
        if len(port_matches) != 1 or port_matches[0] is not target_matches[0]:
            raise InboundError("Managed target tag does not uniquely own the configured loopback port")
        return original, candidate, False

    if port_matches:
        raise InboundError(
            f"TCP/{loopback_port} is already used by inbound {port_matches[0].get('tag')!r}"
        )
    inbounds.append(expected)
    if candidate["inbounds"][:-1] != original["inbounds"]:
        raise InboundError("Internal error: original inbound list changed while building candidate")
    if _one_by_tag(_inbounds(original), source_tag) != _one_by_tag(_inbounds(candidate), source_tag):
        raise InboundError("Internal error: public source inbound was modified")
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
        raise InboundError(f"Could not run Xray config validation in container {container!r}: {exc}") from None
    if result.returncode != 0:
        detail = " ".join((result.stderr or result.stdout or "").split())
        detail = re.sub(r'(?i)(privateKey|password|token)\s*[:=]\s*[^\s,;]+', r'\1=[redacted]', detail)
        detail = re.sub(r'(?i)("privateKey"\s*:\s*")[^"]+', r'\1[redacted]', detail)
        raise InboundError(
            f"Xray rejected the complete Config Profile candidate (exit {result.returncode}): {detail[:400]}"
        )


def _secure_directory(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise InboundError(f"Symlink in protected state path: {component}")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.geteuid():
        raise InboundError(f"Protected state directory must be owned by the effective user: {path}")


def _atomic_json(path: Path, document: dict[str, Any]) -> None:
    if path.is_symlink():
        raise InboundError(f"Refusing to overwrite symlinked state file: {path}")
    _secure_directory(path.parent)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(document, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_state(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any] | None:
    target = Path(path)
    if target.is_symlink():
        raise InboundError(f"Refusing a symlinked inbound state file: {target}")
    if not target.exists():
        return None
    info = target.stat()
    if (not target.is_file() or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise InboundError(
            f"Unsafe inbound state file {target}; expected an effective-user-owned regular file with mode 0600"
        )
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise InboundError(f"Cannot read inbound state file {target}") from None
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise InboundError("Inbound state file has an unsupported schema")
    return data


def write_backup(backup_dir: str | Path, *, operation: str, profile_uuid: str,
                 profile_name: str, before_config: dict[str, Any],
                 after_config: dict[str, Any]) -> Path:
    directory = Path(backup_dir)
    _secure_directory(directory)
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
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(directory))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(document, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.link(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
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
            f"Config Profile changed after preview; no stale PATCH was attempted. Backup: {backup}"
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
            raise InboundError("Config Profile read-back mismatch after PATCH")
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
                f"PATCH outcome is uncertain; automatic retry/rollback is unsafe. "
                f"Inspect Panel and restore from {backup}. Read-back error: {read_error}"
            ) from original
        if current == after:
            return backup
        if current == before:
            raise InboundError(
                f"Panel still has the original Config Profile; no change is active. Backup: {backup}. Cause: {original}"
            ) from original
        raise InboundError(
            f"Config Profile changed concurrently after PATCH; no rollback overwrote the newer state. "
            f"Inspect Panel and use backup {backup}. Cause: {original}"
        ) from original


def _require_confirmation(expected: str, prompt: str) -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Applying a Config Profile change requires an interactive terminal")
    print(prompt)
    answer = input(f"Type {expected} to continue: ").strip()
    if answer != expected:
        raise InboundError("Operation cancelled; the Config Profile was not changed")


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
        before_patch=lambda: _atomic_json(Path(state_file), pending),
    )
    active = _state_document(
        status="ACTIVE", plan=plan, target_tag=target_tag,
        loopback_host=loopback_host, loopback_port=loopback_port,
        source_tag=source_tag, backup=backup,
    )
    _atomic_json(Path(state_file), active)
    return {"applied": True, "status": "ACTIVE", "backup": str(backup),
            "profile_name": plan["profile_name"], "port": loopback_port}


def remove(panel: dict[str, Any], *, state_file: str | Path = DEFAULT_STATE_FILE,
           backup_dir: str | Path = DEFAULT_BACKUP_DIR,
           api_call_fn: Callable | None = None,
           xray_validator: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    state = read_state(state_file)
    if not state or state.get("status") != "ACTIVE":
        raise InboundError("No ACTIVE managed loopback inbound state exists; refusing an untracked removal")
    profile_uuid = _validate_uuid(state.get("profile_uuid"))
    profile_name = state.get("profile_name")
    if not isinstance(profile_name, str) or not profile_name:
        raise InboundError("Managed inbound state has no valid Config Profile name")
    profile = get_profile(panel, profile_uuid, profile_name, api_call_fn)
    before = copy.deepcopy(profile["config"])
    items = _inbounds(before)
    target_tag = state.get("target_tag")
    target_matches = [item for item in items if item.get("tag") == target_tag]
    if len(target_matches) != 1:
        raise InboundError("Managed inbound tag is missing or duplicated; manual review is required")
    target = target_matches[0]
    if sha256_json(target) != state.get("inbound_sha256"):
        raise InboundError("Managed inbound has drifted since creation; refusing automatic removal")
    expected_listen = state.get("listen")
    expected_port = state.get("port")
    if (not isinstance(expected_port, int) or isinstance(expected_port, bool)
            or not 1024 <= expected_port <= 65535 or expected_port == DEFAULT_PUBLIC_PORT
            or expected_listen != DEFAULT_LOOPBACK_HOST
            or target.get("listen") != expected_listen or target.get("port") != expected_port
            or target.get("protocol") != "vless"):
        raise InboundError("Managed inbound identity no longer matches the recorded loopback VLESS endpoint")
    stream = target.get("streamSettings")
    if not isinstance(stream, dict) or stream.get("security") != "reality":
        raise InboundError("Managed inbound is no longer VLESS/REALITY")
    sockopt = stream.get("sockopt")
    if not isinstance(sockopt, dict) or sockopt.get("acceptProxyProtocol") is not True:
        raise InboundError("Managed inbound no longer has acceptProxyProtocol=true")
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
        before_patch=lambda: _atomic_json(Path(state_file), pending_state),
    )
    state["status"] = "REMOVED"
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["last_backup_path"] = str(backup)
    _atomic_json(Path(state_file), state)
    return {"removed": True, "status": "REMOVED", "backup": str(backup),
            "profile_name": profile_name}


def inspect_status(panel: dict[str, Any], state_file: str | Path = DEFAULT_STATE_FILE,
                   api_call_fn: Callable | None = None) -> dict[str, Any]:
    state = read_state(state_file)
    if not state:
        return {"state": "NOT_CONFIGURED", "message": "No managed inbound state is recorded"}
    if state.get("status") == "PENDING":
        return {"state": "PENDING", "message": "Previous operation was interrupted; inspect Panel before retrying"}
    if state.get("status") not in ("ACTIVE", "REMOVED"):
        return {"state": "UNKNOWN", "message": "Unsupported local inbound state"}
    profile = get_profile(panel, _validate_uuid(state.get("profile_uuid")),
                          state.get("profile_name"), api_call_fn)
    items = _inbounds(profile["config"])
    matches = [item for item in items if item.get("tag") == state.get("target_tag")]
    if state.get("status") == "REMOVED":
        if matches:
            return {"state": "DRIFTED", "message": "Inbound reappeared after managed removal; review required"}
        return {"state": "OFF", "profile_name": state.get("profile_name")}
    if len(matches) != 1:
        return {"state": "DRIFTED", "message": "Managed inbound is missing or duplicated"}
    target = matches[0]
    if sha256_json(target) != state.get("inbound_sha256"):
        return {"state": "DRIFTED", "message": "Managed inbound differs from the recorded fingerprint"}
    return {"state": "ACTIVE", "profile_name": state.get("profile_name"),
            "listen": state.get("listen"), "port": state.get("port"),
            "target_tag": state.get("target_tag")}


def print_status(status: dict[str, Any], *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(status, ensure_ascii=False, sort_keys=True))
        return
    print(f"Xray HAProxy inbound: {status.get('state', 'UNKNOWN')}")
    if status.get("profile_name"):
        print(f"Config Profile: {status['profile_name']}")
    if status.get("listen") and status.get("port"):
        print(f"Listener: {status['listen']}:{status['port']} ({status.get('target_tag', DEFAULT_TARGET_TAG)})")
    if status.get("message"):
        print(status["message"])


def interactive_menu(state_file: str | Path = DEFAULT_STATE_FILE,
                     api_state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE) -> int:
    if os.geteuid() != 0:
        raise InboundError("Xray inbound management must run as root to use the protected API credential store")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Xray inbound management requires a TTY")
    panel = _load_panel(api_state_file)
    while True:
        status = inspect_status(panel, state_file)
        print("\nREMNAWAVE / XRAY LOOPBACK BACKEND")
        print_status(status)
        if status["state"] in ("NOT_CONFIGURED", "OFF"):
            print("  1. Preview / add loopback inbound")
            print("  0. Back")
            choice = input("Select: ").strip()
            if choice == "0":
                return 0
            if choice != "1":
                print("Invalid selection")
                continue
            profile_uuid, profile_name = select_profile(panel)
            plan = prepare(panel, profile_uuid=profile_uuid, profile_name=profile_name)
            print(f"\nCandidate: {DEFAULT_TARGET_TAG} -> {DEFAULT_LOOPBACK_HOST}:{DEFAULT_LOOPBACK_PORT}")
            print("REALITY privateKey, shortIds, serverNames and fallback are cloned unchanged.")
            print("The public :443 inbound is preserved byte-for-byte in the candidate.")
            print("Full candidate passed Xray config test; no Panel mutation has occurred.")
            if not plan["changed"]:
                print("Matching inbound already exists but is not tracked by Server Deployment; no adoption/removal is offered.")
                continue
            _require_confirmation(
                "SINGLE-NODE",
                "Confirm this Config Profile is assigned only to the intended disposable/test Node. If shared with another Node, cancel and use a dedicated profile.",
            )
            _require_confirmation("PATCH", "A protected backup will be created before the Panel PATCH.")
            result = apply(panel, plan, state_file=state_file)
            print(f"Applied: {result['status']}; backup: {result['backup']}")
            print("Next: in Node → Core Configuration, enable Steal-Haproxy on the intended Node; then enable it in the same Internal Squad(s) as Steal.")
        elif status["state"] == "ACTIVE":
            print("  1. Status / verify")
            print("  2. Remove managed inbound")
            print("  0. Back")
            choice = input("Select: ").strip()
            if choice == "0":
                return 0
            if choice == "1":
                continue
            if choice == "2":
                _require_confirmation("REMOVE", "The managed loopback inbound will be removed from this Config Profile.")
                result = remove(panel, state_file=state_file)
                print(f"Removed; backup: {result['backup']}")
            else:
                print("Invalid selection")
        else:
            print("  1. Status / verify")
            print("  0. Back")
            choice = input("Select: ").strip()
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
            raise InboundError("This operation must run as root to use the protected API credential store")
        if args.action == "menu":
            return interactive_menu(args.state_file, args.api_state_file)
        panel = _load_panel(args.api_state_file)
        if args.action == "status":
            print_status(inspect_status(panel, args.state_file), as_json=args.json)
            return 0
        if args.action == "remove":
            state = read_state(args.state_file)
            if not state:
                raise InboundError("No managed inbound state exists")
            recorded_uuid = _validate_uuid(state.get("profile_uuid"))
            if args.profile_uuid and _validate_uuid(args.profile_uuid) != recorded_uuid:
                raise InboundError(
                    "Requested Config Profile UUID does not match the profile recorded for this managed inbound"
                )
            _require_confirmation("REMOVE", "The managed loopback inbound will be removed from its Config Profile.")
            result = remove(panel, state_file=args.state_file, backup_dir=args.backup_dir)
            print(f"Removed managed inbound; backup: {result['backup']}")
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
        print(f"Config Profile: {profile_name}")
        print(f"Target: {args.target_tag} -> {args.loopback_host}:{args.loopback_port}")
        print(f"Action: {'add' if plan['changed'] else 'already present'}")
        print("REALITY privateKey, shortIds, serverNames and fallback are preserved from the source inbound.")
        print("The public source inbound is unchanged; Node/Squad activation is not performed by this tool.")
        if args.action == "preview":
            print("DRY-RUN: no Panel PATCH, backup or state change was made.")
            return 0
        if not plan["changed"]:
            raise InboundError("Matching inbound already exists but is not tracked; refusing automatic adoption")
        _require_confirmation(
            "SINGLE-NODE",
            "Confirm this Config Profile is assigned only to the intended disposable/test Node. If shared with another Node, cancel and use a dedicated profile.",
        )
        _require_confirmation("PATCH", "A protected backup will be created before the Panel PATCH.")
        result = apply(
            panel, plan, state_file=args.state_file, backup_dir=args.backup_dir,
            source_tag=args.source_tag, target_tag=args.target_tag,
            loopback_host=args.loopback_host, loopback_port=args.loopback_port,
        )
        print(f"Applied: {result['status']}; backup: {result.get('backup', 'not required')}")
        print("Next: in Node → Core Configuration, enable Steal-Haproxy on the intended Node; then enable it in the same Internal Squad(s) as Steal.")
        return 0
    except (InboundError, remnawave_api.RemnawaveAPIError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
