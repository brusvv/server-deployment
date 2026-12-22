#!/usr/bin/env python3
"""Transactional IPv4 RU nftables Guard for server-deployment.

Only the owned inet rw-guard table is managed. The module requires a
complete validated ru.zone snapshot, verifies table ownership before replace,
checks the complete nft batch before applying, backs up live/persistent state,
and compensates failures without touching unrelated nftables tables.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing.server_guard import ServerGuardError, ZoneSnapshot, load_ru_zone  # noqa: E402

TABLE_FAMILY = "inet"
TABLE_NAME = "rw-guard"
TABLE_KEY = f"{TABLE_FAMILY} {TABLE_NAME}"
OWNER_PREFIX = "server-deployment:ru-guard:v1"
DEFAULT_NFT_BIN = "/usr/sbin/nft"
DEFAULT_ZONE_FILE = Path("/etc/nftables.d/ru.zone")
DEFAULT_RULES_FILE = Path("/etc/nftables.d/ru-guard.nft")
DEFAULT_HOOK_FILE = Path("/etc/network/if-up.d/ru-guard")
DEFAULT_BACKUP_DIR = remnawave_api.DEFAULT_STATE_DIR / "routing" / "backups"
MAX_BACKUP_TABLE_BYTES = 64 * 1024 * 1024


def _operator_text(english: str, russian: str) -> str:
    """Select operator-facing CLI text while preserving nftables identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


class NftGuardError(RuntimeError):
    """nftables source, inspection, staging or apply error."""


@dataclass(frozen=True, slots=True)
class NftState:
    table_exists: bool
    table_text: str | None
    table_owned: bool
    rules_file_exists: bool
    rules_file_bytes: bytes | None
    rules_file_mode: int | None
    hook_file_exists: bool
    hook_file_bytes: bytes | None
    hook_file_mode: int | None
    table_handle: int | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class NftPlan:
    zone: ZoneSnapshot
    table_text: str
    table_sha256: str
    current: NftState
    table_changed: bool
    rules_file_changed: bool
    hook_file_changed: bool

    @property
    def changed(self) -> bool:
        return self.table_changed or self.rules_file_changed or self.hook_file_changed

    def summary(self) -> dict[str, Any]:
        return {
            "table": TABLE_KEY,
            "changed": self.changed,
            "table_changed": self.table_changed,
            "rules_file_changed": self.rules_file_changed,
            "hook_file_changed": self.hook_file_changed,
            "owner_marker": OWNER_PREFIX,
            "ipv6_policy": "not managed; source ru.zone and rules are IPv4-only",
            "zone": {
                "path": self.zone.path,
                "sha256": self.zone.sha256,
                "raw_records": self.zone.raw_record_count,
                "unique_ipv4_networks": self.zone.unique_network_count,
                "collapsed_ipv4_networks": len(self.zone.networks),
            },
            "nft_table_sha256": self.table_sha256,
            "existing_table": self.current.table_exists,
            "existing_table_owned": self.current.table_owned,
            "rules_file_exists": self.current.rules_file_exists,
            "hook_file_exists": self.current.hook_file_exists,
        }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_nft_table(zone: ZoneSnapshot) -> str:
    """Render the gen_ru_guard.py policy with a stable server-deployment owner marker."""
    if not zone.networks:
        raise NftGuardError("validated RU-zone snapshot contains no IPv4 networks")
    elements = ",\n      ".join(str(network) for network in zone.networks)
    marker = f"{OWNER_PREFIX} zone_sha256={zone.sha256}"
    return (
        f"table inet {TABLE_NAME} {{\n"
        f'  comment "{marker}";\n'
        "  set ru4 {\n"
        "    type ipv4_addr\n"
        "    flags interval\n"
        "    auto-merge\n"
        "    elements = {\n"
        f"      {elements}\n"
        "    }\n"
        "  }\n"
        "  chain output {\n"
        "    type filter hook output priority 0; policy accept;\n"
        "    ct state new ip daddr @ru4 counter drop\n"
        "  }\n"
        "  chain forward {\n"
        "    type filter hook forward priority 0; policy accept;\n"
        "    ct state new ip daddr @ru4 counter drop\n"
        "  }\n"
        "}\n"
    )


def render_ifup_hook(
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
) -> str:
    """Persistent if-up hook; unknown same-named tables are never deleted."""
    nft = shlex.quote(nft_bin)
    rules = shlex.quote(str(rules_file))
    owner = shlex.quote(OWNER_PREFIX)
    return f"""#!/bin/sh
set -eu

NFT={nft}
RULES={rules}
OWNER={owner}

if [ ! -x "$NFT" ]; then
  echo "RU Guard: nft binary is unavailable: $NFT" >&2
  exit 1
fi
if [ ! -f "$RULES" ]; then
  echo "RU Guard: rules file is missing: $RULES" >&2
  exit 1
fi

if "$NFT" list table inet rw-guard >/dev/null 2>&1; then
  CURRENT=$("$NFT" -s -y list table inet rw-guard)
  case "$CURRENT" in
    *"$OWNER"*) ;;
    *)
      echo "RU Guard: inet rw-guard exists but is not owned by server-deployment" >&2
      exit 1
      ;;
  esac
  BATCH=$(mktemp /run/server-deployment-ru-guard.XXXXXX)
  trap 'rm -f "$BATCH"' EXIT HUP INT TERM
  printf '%s\\n' 'delete table inet rw-guard' > "$BATCH"
  cat "$RULES" >> "$BATCH"
  "$NFT" -c -f "$BATCH"
  "$NFT" -f "$BATCH"
else
  "$NFT" -c -f "$RULES"
  "$NFT" -f "$RULES"
fi
"""


def _run(
    runner: Callable[..., Any],
    command: list[str],
    *,
    timeout: int = 60,
) -> Any:
    try:
        result = runner(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
        raise NftGuardError(
            f"command failed to start or timed out: {Path(command[0]).name}: {exc}"
        ) from exc
    if getattr(result, "returncode", 1) != 0:
        stderr = (getattr(result, "stderr", "") or "").strip()
        raise NftGuardError(
            f"{Path(command[0]).name} {' '.join(command[1:])} failed: "
            f"{stderr or 'non-zero exit status'}"
        )
    return result


def _list_tables(
    nft_bin: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> set[tuple[str, str]]:
    result = _run(runner, [nft_bin, "-j", "list", "tables"])
    try:
        document = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise NftGuardError("nft returned invalid JSON for list tables") from exc
    if not isinstance(document, dict) or not isinstance(document.get("nftables"), list):
        raise NftGuardError("nft list tables JSON has an unexpected shape")
    tables: set[tuple[str, str]] = set()
    for entry in document["nftables"]:
        if not isinstance(entry, dict) or "table" not in entry:
            continue
        table = entry["table"]
        if isinstance(table, dict):
            family, name = table.get("family"), table.get("name")
            if isinstance(family, str) and isinstance(name, str):
                tables.add((family, name))
    return tables


def _list_table_handle(
    nft_bin: str,
    family: str,
    name: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> int:
    """Return the kernel handle for one named table; fail closed if unavailable."""
    result = _run(runner, [nft_bin, "-j", "-a", "list", "tables"])
    try:
        document = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise NftGuardError("nft returned invalid JSON for handle-aware list tables") from exc
    entries = document.get("nftables") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise NftGuardError("nft handle-aware list tables JSON has an unexpected shape")

    matches = [
        item["table"]
        for item in entries
        if isinstance(item, dict)
        and isinstance(item.get("table"), dict)
        and item["table"].get("family") == family
        and item["table"].get("name") == name
    ]
    if len(matches) != 1:
        raise NftGuardError(
            f"nft handle-aware list tables returned {len(matches)} entries for {family} {name}"
        )
    handle = matches[0].get("handle")
    if not isinstance(handle, int) or isinstance(handle, bool) or handle < 1:
        raise NftGuardError(f"nft returned an invalid table handle for {family} {name}")
    return handle


def _looks_like_legacy_ru_guard(table_text: str) -> bool:
    """Recognize only the narrow table shape emitted by the original gen_ru_guard.py."""
    required = (
        "table inet rw-guard",
        "set ru4",
        "type ipv4_addr",
        "flags interval",
        "auto-merge",
        "chain output",
        "hook output",
        "chain forward",
        "hook forward",
        "ct state new",
        "ip daddr @ru4",
        "counter",
        "drop",
    )
    return all(token in table_text for token in required)


def _is_owned_table(table_text: str) -> bool:
    return OWNER_PREFIX in table_text or _looks_like_legacy_ru_guard(table_text)


def _is_current_table(table_text: str, zone_sha256: str) -> bool:
    return (
        f"{OWNER_PREFIX} zone_sha256={zone_sha256}" in table_text
        and "set ru4" in table_text
        and "type ipv4_addr" in table_text
        and "flags interval" in table_text
        and "auto-merge" in table_text
        and "chain output" in table_text
        and "chain forward" in table_text
        and table_text.count("ct state new") == 2
        and table_text.count("counter") == 2
        and table_text.count("drop") == 2
    )


def _safe_existing_file(path: Path, label: str) -> bytes | None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in {label} path: {component}")
    if not path.exists():
        return None
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise NftGuardError(f"{label} is not a regular file: {path}")
        if info.st_size > MAX_BACKUP_TABLE_BYTES:
            raise NftGuardError(f"{label} exceeds 64 MiB: {path}")
        return path.read_bytes()
    except OSError as exc:
        raise NftGuardError(f"cannot read {label} {path}: {exc}") from exc


def inspect_nft_state(
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
    allow_foreign_table: bool = False,
    include_table_handle: bool = False,
) -> NftState:
    tables = _list_tables(nft_bin, runner=runner)
    exists = (TABLE_FAMILY, TABLE_NAME) in tables
    table_text: str | None = None
    table_handle: int | None = None
    owned = False
    if exists:
        if include_table_handle:
            table_handle = _list_table_handle(
                nft_bin, TABLE_FAMILY, TABLE_NAME, runner=runner
            )
        result = _run(
            runner,
            [nft_bin, "-s", "-y", "list", "table", TABLE_FAMILY, TABLE_NAME],
        )
        table_text = result.stdout
        owned = _is_owned_table(table_text)
        if not owned and not allow_foreign_table:
            raise NftGuardError(
                f"table {TABLE_KEY} already exists but is not owned by server-deployment; refusing to replace it"
            )

    rules_path = Path(rules_file)
    hook_path = Path(hook_file)
    rules_bytes = _safe_existing_file(rules_path, "RU Guard rules file")
    hook_bytes = _safe_existing_file(hook_path, "RU Guard if-up hook")
    if rules_bytes is not None:
        text = rules_bytes.decode("utf-8", errors="replace")
        if OWNER_PREFIX not in text and not _looks_like_legacy_ru_guard(text):
            raise NftGuardError(
                f"existing rules file {rules_path} is not a recognized Server Deployment RU Guard file"
            )
    if hook_bytes is not None:
        hook_text = hook_bytes.decode("utf-8", errors="replace")
        if "ru-guard.nft" not in hook_text or "nft" not in hook_text:
            raise NftGuardError(
                f"existing hook {hook_path} is not a recognized RU Guard hook; refusing to overwrite it"
            )
    return NftState(
        table_exists=exists,
        table_text=table_text,
        table_owned=owned,
        rules_file_exists=rules_bytes is not None,
        rules_file_bytes=rules_bytes,
        rules_file_mode=(
            stat.S_IMODE(rules_path.stat().st_mode) if rules_bytes is not None else None
        ),
        hook_file_exists=hook_bytes is not None,
        hook_file_bytes=hook_bytes,
        hook_file_mode=(
            stat.S_IMODE(hook_path.stat().st_mode) if hook_bytes is not None else None
        ),
        table_handle=table_handle,
    )


def build_nft_plan(
    zone_path: str | Path,
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
) -> NftPlan:
    try:
        zone = load_ru_zone(zone_path)
    except ServerGuardError as exc:
        raise NftGuardError(f"RU-zone preflight failed: {exc}") from exc
    state = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    table_text = render_nft_table(zone)
    hook_text = render_ifup_hook(nft_bin=nft_bin, rules_file=rules_file)
    table_changed = not (
        state.table_exists
        and state.table_text is not None
        and _is_current_table(state.table_text, zone.sha256)
    )
    rules_file_changed = (
        state.rules_file_bytes != table_text.encode("utf-8")
        or (state.rules_file_exists and state.rules_file_mode != 0o644)
    )
    hook_file_changed = (
        state.hook_file_bytes != hook_text.encode("utf-8")
        or (state.hook_file_exists and state.hook_file_mode != 0o755)
    )
    return NftPlan(
        zone=zone,
        table_text=table_text,
        table_sha256=_sha256(table_text.encode("utf-8")),
        current=state,
        table_changed=table_changed,
        rules_file_changed=rules_file_changed,
        hook_file_changed=hook_file_changed,
    )


def _write_atomic(
    path: Path,
    content: bytes,
    *,
    mode: int,
    create_parent_mode: int = 0o755,
    replace_existing: bool = True,
) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in target path: {component}")
    parent = path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=create_parent_mode)
    except OSError as exc:
        raise NftGuardError(f"cannot create target directory {parent}: {exc}") from exc
    if not replace_existing and os.path.lexists(path):
        raise NftGuardError(f"create-only target already exists: {path}")
    if path.exists() and not path.is_file():
        raise NftGuardError(f"target path is not a regular file: {path}")
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(parent))
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(temporary, path)
            os.chmod(path, mode)
        else:
            try:
                # A same-directory hard link publishes the fully-fsynced inode
                # only if the destination is still absent. Unlike os.replace,
                # it cannot overwrite a file created after preview/revalidation.
                os.link(temporary, path, follow_symlinks=False)
            except FileExistsError as exc:
                raise NftGuardError(
                    f"create-only target appeared before publication: {path}"
                ) from exc
            os.unlink(temporary)
        directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _backup(directory: Path, plan: NftPlan) -> Path:
    for component in (directory, *directory.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in nft backup path: {component}")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"nft-ru-guard-{timestamp}.json"
    suffix = 1
    while path.exists():
        path = directory / f"nft-ru-guard-{timestamp}-{suffix}.json"
        suffix += 1
    document = {
        "schema_version": 1,
        "kind": "server-deployment-nft-ru-guard",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "zone_sha256": plan.zone.sha256,
        "zone_records": plan.zone.raw_record_count,
        "zone_unique_networks": plan.zone.unique_network_count,
        "table_existed": plan.current.table_exists,
        "table_text_base64": (
            base64.b64encode(plan.current.table_text.encode("utf-8")).decode("ascii")
            if plan.current.table_text is not None else None
        ),
        "rules_file_existed": plan.current.rules_file_exists,
        "rules_file_mode": plan.current.rules_file_mode,
        "rules_file_base64": (
            base64.b64encode(plan.current.rules_file_bytes).decode("ascii")
            if plan.current.rules_file_bytes is not None else None
        ),
        "hook_file_existed": plan.current.hook_file_exists,
        "hook_file_mode": plan.current.hook_file_mode,
        "hook_file_base64": (
            base64.b64encode(plan.current.hook_file_bytes).decode("ascii")
            if plan.current.hook_file_bytes is not None else None
        ),
        "new_table_sha256": plan.table_sha256,
    }
    _write_atomic(
        path,
        (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        mode=0o600,
        create_parent_mode=0o700,
        replace_existing=False,
    )
    return path


def _restore_file(
    path: Path,
    *,
    existed_before: bool,
    content: bytes | None,
    mode: int,
    expected_current: bytes,
    expected_current_mode: int,
) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in restore path: {component}")
    try:
        if not path.is_file():
            raise NftGuardError(f"persistent file changed or disappeared during rollback: {path}")
        if path.read_bytes() != expected_current:
            raise NftGuardError(
                f"persistent file changed externally during rollback; refusing to overwrite: {path}"
            )
        if stat.S_IMODE(path.stat().st_mode) != expected_current_mode:
            raise NftGuardError(
                f"persistent file permissions changed externally during rollback; refusing to overwrite: {path}"
            )
    except OSError as exc:
        raise NftGuardError(f"cannot verify persistent file before rollback {path}: {exc}") from exc

    if existed_before:
        if content is None:
            raise NftGuardError(f"backup for existing file {path} is missing")
        _replace_managed_file(
            path,
            expected_current=expected_current,
            expected_current_mode=expected_current_mode,
            content=content,
            mode=mode,
            label="RU Guard persistent file",
        )
    else:
        _remove_managed_file(
            path,
            expected=expected_current,
            expected_mode=expected_current_mode,
            label="RU Guard persistent file",
        )


def _table_batch(table_text: str, *, table_exists: bool) -> str:
    prefix = f"delete table {TABLE_FAMILY} {TABLE_NAME}\n" if table_exists else ""
    return prefix + table_text


def _apply_nft_batch(
    batch_text: str,
    *,
    nft_bin: str,
    runner: Callable[..., Any],
    temp_dir: Path,
) -> None:
    temp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".ru-guard-batch.", suffix=".nft", dir=str(temp_dir)
    )
    path = Path(temporary)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(batch_text)
            stream.flush()
            os.fsync(stream.fileno())
        _run(runner, [nft_bin, "-c", "-f", str(path)])
        _run(runner, [nft_bin, "-f", str(path)])
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _preflight_nft_namespace(
    table_text: str,
    *,
    nft_bin: str,
    runner: Callable[..., Any] = subprocess.run,
    unshare_bin: str | None = None,
) -> dict[str, str]:
    """Apply the candidate table in a disposable network namespace.

    This borrows MTProxyL's useful kernel-level preflight, but deliberately
    tests only the candidate table in an empty namespace. The live host table
    is never deleted or modified by this check. The regular nft -c batch check
    remains mandatory during the actual apply.
    """
    namespace_tool = unshare_bin or shutil.which("unshare")
    if not namespace_tool:
        return {
            "status": "SKIPPED",
            "method": "isolated_network_namespace",
            "reason": "unshare is not installed; nft -c remains the mandatory pre-apply check",
        }

    try:
        probe = runner(
            [namespace_tool, "--net", "--", "true"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
        return {
            "status": "SKIPPED",
            "method": "isolated_network_namespace",
            "reason": f"network namespace is unavailable: {str(exc)[:240]}",
        }
    if getattr(probe, "returncode", 1) != 0:
        detail = (getattr(probe, "stderr", "") or "").strip()
        return {
            "status": "SKIPPED",
            "method": "isolated_network_namespace",
            "reason": (
                f"network namespace is unavailable: {detail[:240]}"
                if detail else "unshare --net probe returned a non-zero status"
            ),
        }

    descriptor, temporary = tempfile.mkstemp(
        prefix=".ru-guard-netns-preflight.", suffix=".nft"
    )
    path = Path(temporary)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(table_text)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            _run(
                runner,
                [namespace_tool, "--net", "--", nft_bin, "-f", str(path)],
                timeout=60,
            )
        except NftGuardError as exc:
            raise NftGuardError(
                f"isolated network-namespace nftables preflight failed: {exc}"
            ) from exc
    finally:
        try:
            path.unlink()
        except OSError:
            pass

    return {
        "status": "PASS",
        "method": "isolated_network_namespace",
        "reason": "candidate nft table was applied successfully in a disposable network namespace",
    }


def _restore_live_table(
    plan: NftPlan,
    *,
    nft_bin: str,
    runner: Callable[..., Any],
    temp_dir: Path,
) -> None:
    current_tables = _list_tables(nft_bin, runner=runner)
    current_exists = (TABLE_FAMILY, TABLE_NAME) in current_tables
    current_text: str | None = None
    if current_exists:
        current_text = _run(
            runner,
            [nft_bin, "-s", "-y", "list", "table", TABLE_FAMILY, TABLE_NAME],
        ).stdout

    before_text = plan.current.table_text
    already_before = (
        current_exists and before_text is not None and current_text == before_text
    ) or (not current_exists and not plan.current.table_exists)
    if already_before:
        return

    expected_new_marker = f"{OWNER_PREFIX} zone_sha256={plan.zone.sha256}"
    current_is_new = current_text is not None and expected_new_marker in current_text
    if current_exists and not current_is_new:
        raise NftGuardError(
            "nftables table changed after RU Guard apply; refusing to overwrite newer external state"
        )

    if plan.current.table_exists:
        if before_text is None:
            raise NftGuardError("previous nftables table snapshot is missing")
        restore = _table_batch(before_text, table_exists=current_exists)
        _apply_nft_batch(restore, nft_bin=nft_bin, runner=runner, temp_dir=temp_dir)
    elif current_exists:
        _run(runner, [nft_bin, "delete", "table", TABLE_FAMILY, TABLE_NAME])


def preview_nft_guard(
    zone_path: str | Path = DEFAULT_ZONE_FILE,
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    plan = build_nft_plan(
        zone_path,
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    kernel_preflight = _preflight_nft_namespace(
        plan.table_text,
        nft_bin=nft_bin,
        runner=runner,
    )
    return {**plan.summary(), "kernel_preflight": kernel_preflight}


def apply_nft_guard(
    zone_path: str | Path = DEFAULT_ZONE_FILE,
    *,
    confirmed: bool = False,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    state_dir: str | Path = remnawave_api.DEFAULT_STATE_DIR,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    if confirmed is not True:
        raise NftGuardError("nftables RU Guard apply requires explicit confirmation")
    plan = build_nft_plan(
        zone_path,
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    if not plan.changed:
        return {**plan.summary(), "applied": False, "reason": "already_current"}

    # Optimistic concurrency check covers the live table and both persistent
    # files. Do not overwrite another administrator's state after preview.
    latest_state = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    if latest_state != plan.current:
        raise NftGuardError("nftables table or persistent files changed after preview; no overwrite was attempted")

    # Kernel-level smoke test in an isolated namespace before any live host
    # mutation. If unshare is unavailable, the mandatory nft -c check below
    # still runs against the exact transactional batch.
    kernel_preflight = _preflight_nft_namespace(
        plan.table_text,
        nft_bin=nft_bin,
        runner=runner,
    )
    backup = _backup(Path(backup_dir), plan)
    rules_path = Path(rules_file)
    hook_path = Path(hook_file)
    previous_rules_mode = plan.current.rules_file_mode if plan.current.rules_file_mode is not None else 0o644
    previous_hook_mode = plan.current.hook_file_mode if plan.current.hook_file_mode is not None else 0o755
    rules_written = False
    hook_written = False
    live_attempted = False
    temp_dir = Path(state_dir) / "routing" / "staging"

    try:
        if plan.rules_file_changed:
            _write_atomic(rules_path, plan.table_text.encode("utf-8"), mode=0o644)
            rules_written = True
        if plan.hook_file_changed:
            hook_text = render_ifup_hook(nft_bin=nft_bin, rules_file=rules_path)
            _write_atomic(hook_path, hook_text.encode("utf-8"), mode=0o755)
            hook_written = True

        if plan.table_changed:
            batch = _table_batch(plan.table_text, table_exists=plan.current.table_exists)
            live_attempted = True  # A timeout may happen after nft commits the batch.
            _apply_nft_batch(
                batch,
                nft_bin=nft_bin,
                runner=runner,
                temp_dir=temp_dir,
            )
        tables = _list_tables(nft_bin, runner=runner)
        if (TABLE_FAMILY, TABLE_NAME) not in tables:
            raise NftGuardError("nft reported success but the RU Guard table is absent")
        current_text = _run(
            runner,
            [nft_bin, "-s", "-y", "list", "table", TABLE_FAMILY, TABLE_NAME],
        ).stdout
        if not _is_current_table(current_text, plan.zone.sha256):
            raise NftGuardError("live RU Guard table read-back does not match generated policy")
    except Exception as original:  # noqa: BLE001 - compensate all attempted files/live changes
        errors: list[str] = []
        if live_attempted:
            try:
                _restore_live_table(
                    plan,
                    nft_bin=nft_bin,
                    runner=runner,
                    temp_dir=temp_dir,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"live table: {exc}")
        if rules_written:
            try:
                _restore_file(
                    rules_path,
                    existed_before=plan.current.rules_file_exists,
                    content=plan.current.rules_file_bytes,
                    mode=previous_rules_mode,
                    expected_current=plan.table_text.encode("utf-8"),
                    expected_current_mode=0o644,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"rules file: {exc}")
        if hook_written:
            try:
                _restore_file(
                    hook_path,
                    existed_before=plan.current.hook_file_exists,
                    content=plan.current.hook_file_bytes,
                    mode=previous_hook_mode,
                    expected_current=render_ifup_hook(
                        nft_bin=nft_bin,
                        rules_file=rules_path,
                    ).encode("utf-8"),
                    expected_current_mode=0o755,
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"if-up hook: {exc}")
        if errors:
            raise NftGuardError(
                f"nftables RU Guard apply failed and rollback was incomplete: {'; '.join(errors)}. "
                f"Recovery backup: {backup}"
            ) from original
        raise NftGuardError(
            f"nftables RU Guard apply failed; prior table and files were restored. "
            f"Recovery backup: {backup}. Cause: {original}"
        ) from original

    return {
        **plan.summary(),
        "applied": True,
        "backup": str(backup),
        "rules_file": str(rules_path),
        "hook_file": str(hook_path),
        "hook_installed": True,
        "kernel_preflight": kernel_preflight,
    }



def _backup_disable_state(directory: Path, state: NftState) -> Path:
    for component in (directory, *directory.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in nft backup path: {component}")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"nft-ru-guard-disable-{timestamp}.json"
    suffix = 1
    while path.exists():
        path = directory / f"nft-ru-guard-disable-{timestamp}-{suffix}.json"
        suffix += 1
    document = {
        "schema_version": 1,
        "kind": "server-deployment-nft-ru-guard-disable",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "table_existed": state.table_exists,
        "table_text_base64": (
            base64.b64encode(state.table_text.encode("utf-8")).decode("ascii")
            if state.table_text is not None else None
        ),
        "rules_file_existed": state.rules_file_exists,
        "rules_file_mode": state.rules_file_mode,
        "rules_file_base64": (
            base64.b64encode(state.rules_file_bytes).decode("ascii")
            if state.rules_file_bytes is not None else None
        ),
        "hook_file_existed": state.hook_file_exists,
        "hook_file_mode": state.hook_file_mode,
        "hook_file_base64": (
            base64.b64encode(state.hook_file_bytes).decode("ascii")
            if state.hook_file_bytes is not None else None
        ),
    }
    _write_atomic(
        path,
        (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        mode=0o600,
        create_parent_mode=0o700,
        replace_existing=False,
    )
    return path


def _remove_managed_file(path: Path, *, expected: bytes, expected_mode: int, label: str) -> None:
    """Remove only the exact managed inode captured by the pre-disable snapshot.

    Rename the name into a private, unpredictable quarantine first, then verify
    the object that was actually moved. If the name was substituted between
    inspection and rename, put that object back with create-only hard-link
    publication (or leave it in quarantine) instead of deleting external data.
    """
    for component in (path, *path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in {label} path: {component}")

    parent_fd = -1
    file_fd = -1
    try:
        parent_fd = os.open(
            path.parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        parent_info = os.fstat(parent_fd)
        if (
            not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.geteuid()
            or stat.S_IMODE(parent_info.st_mode) & 0o022
            or (stat.S_IMODE(parent_info.st_mode) & 0o700) != 0o700
        ):
            raise NftGuardError(
                f"{label} parent must be owned by the current operator and not group/world writable: {path.parent}"
            )
        name = path.name
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)

        def valid_managed_file(info) -> bool:
            return (
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.geteuid()
                and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == expected_mode
            )

        def identity(info):
            return (
                info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode),
                info.st_uid, info.st_nlink, stat.S_IMODE(info.st_mode),
            )

        if not valid_managed_file(before):
            raise NftGuardError(
                f"{label} is not a single-linked regular file owned by the current operator "
                f"with the expected mode; refusing to remove: {path}"
            )

        flags = (
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        file_fd = os.open(name, flags, dir_fd=parent_fd)
        opened = os.fstat(file_fd)
        if not valid_managed_file(opened) or identity(opened) != identity(before):
            raise NftGuardError(f"{label} changed externally before removal: {path}")

        chunks = []
        while True:
            chunk = os.read(file_fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        if b"".join(chunks) != expected:
            raise NftGuardError(f"{label} changed externally; refusing to remove: {path}")

        after_read = os.fstat(file_fd)
        named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not valid_managed_file(after_read)
            or identity(after_read) != identity(opened)
            or identity(named) != identity(opened)
        ):
            raise NftGuardError(f"{label} changed during pre-delete validation: {path}")

        quarantine_name = f".{name}.server-deployment-remove-{uuid.uuid4().hex}"
        os.rename(name, quarantine_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)

        moved_matches = False
        moved = None
        try:
            moved = os.stat(quarantine_name, dir_fd=parent_fd, follow_symlinks=False)
            if valid_managed_file(moved) and identity(moved) == identity(opened):
                moved_fd = os.open(quarantine_name, flags, dir_fd=parent_fd)
                try:
                    moved_open = os.fstat(moved_fd)
                    moved_chunks = []
                    while True:
                        chunk = os.read(moved_fd, 1024 * 1024)
                        if not chunk:
                            break
                        moved_chunks.append(chunk)
                    moved_after = os.fstat(moved_fd)
                    moved_matches = (
                        valid_managed_file(moved_open)
                        and identity(moved_open) == identity(opened)
                        and identity(moved_after) == identity(opened)
                        and b"".join(moved_chunks) == expected
                    )
                finally:
                    os.close(moved_fd)
        except OSError:
            moved_matches = False

        if moved_matches:
            os.unlink(quarantine_name, dir_fd=parent_fd)
            os.fsync(parent_fd)
            return

        # The path changed during the operation. Restore the moved object only
        # if the original name is still absent; never replace a new occupant.
        try:
            os.link(
                quarantine_name, name,
                src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                follow_symlinks=False,
            )
            os.unlink(quarantine_name, dir_fd=parent_fd)
            os.fsync(parent_fd)
            preserved_at = path
        except OSError:
            os.fsync(parent_fd)
            preserved_at = path.with_name(quarantine_name)
        raise NftGuardError(
            f"{label} changed during removal; the unexpected object was preserved at {preserved_at}"
        )
    except NftGuardError:
        raise
    except OSError as exc:
        raise NftGuardError(f"cannot safely remove {label} {path}: {exc}") from exc
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        if parent_fd >= 0:
            os.close(parent_fd)




def _replace_managed_file(
    path: Path,
    *,
    expected_current: bytes,
    expected_current_mode: int,
    content: bytes,
    mode: int,
    label: str,
) -> None:
    """Replace only the exact existing managed inode; preserve concurrent drift.

    The destination is first renamed to a private quarantine name and verified
    there. New bytes are then published by create-only hard link, so a path
    created by another writer after the rename is never overwritten.
    """
    for component in (path, *path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in {label} path: {component}")

    parent_fd = -1
    current_fd = -1
    temporary_name = ""
    quarantine_name = ""
    quarantined = False

    def valid(info, expected_mode: int) -> bool:
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == expected_mode
        )

    def identity(info):
        return (
            info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode),
            info.st_uid, info.st_nlink, stat.S_IMODE(info.st_mode),
        )

    def read_descriptor(descriptor: int) -> bytes:
        chunks = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)

    try:
        parent_fd = os.open(
            path.parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        name = path.name
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if not valid(before, expected_current_mode):
            raise NftGuardError(
                f"{label} is not a single-linked regular file owned by the current operator "
                f"with the expected mode; refusing to replace: {path}"
            )

        flags = (
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        current_fd = os.open(name, flags, dir_fd=parent_fd)
        opened = os.fstat(current_fd)
        if not valid(opened, expected_current_mode) or identity(opened) != identity(before):
            raise NftGuardError(f"{label} changed externally before replacement: {path}")
        if read_descriptor(current_fd) != expected_current:
            raise NftGuardError(f"{label} changed externally; refusing to replace: {path}")
        after_read = os.fstat(current_fd)
        named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not valid(after_read, expected_current_mode)
            or identity(after_read) != identity(opened)
            or identity(named) != identity(opened)
        ):
            raise NftGuardError(f"{label} changed during pre-replacement validation: {path}")

        token = uuid.uuid4().hex
        temporary_name = f".{name}.server-deployment-new-{token}"
        quarantine_name = f".{name}.server-deployment-before-{token}"
        create_flags = (
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        temporary_fd = os.open(temporary_name, create_flags, 0o600, dir_fd=parent_fd)
        try:
            os.fchmod(temporary_fd, mode)
            view = memoryview(content)
            while view:
                written = os.write(temporary_fd, view)
                if written <= 0:
                    raise OSError("short write while preparing replacement file")
                view = view[written:]
            os.fsync(temporary_fd)
            prepared_info = os.fstat(temporary_fd)
            prepared_identity = (
                prepared_info.st_dev, prepared_info.st_ino,
                stat.S_IFMT(prepared_info.st_mode), prepared_info.st_uid,
                stat.S_IMODE(prepared_info.st_mode),
            )
        finally:
            os.close(temporary_fd)

        os.rename(name, quarantine_name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        quarantined = True
        os.fsync(parent_fd)

        moved = os.stat(quarantine_name, dir_fd=parent_fd, follow_symlinks=False)
        moved_fd = os.open(quarantine_name, flags, dir_fd=parent_fd)
        try:
            moved_open = os.fstat(moved_fd)
            moved_bytes = read_descriptor(moved_fd)
            moved_after = os.fstat(moved_fd)
            moved_matches = (
                valid(moved_open, expected_current_mode)
                and identity(moved_open) == identity(opened)
                and identity(moved_after) == identity(opened)
                and identity(moved) == identity(opened)
                and moved_bytes == expected_current
            )
        finally:
            os.close(moved_fd)
        if not moved_matches:
            try:
                os.link(
                    quarantine_name, name,
                    src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                    follow_symlinks=False,
                )
                os.unlink(quarantine_name, dir_fd=parent_fd)
                quarantined = False
                os.fsync(parent_fd)
                preserved_at = path
            except OSError:
                preserved_at = path.with_name(quarantine_name)
                os.fsync(parent_fd)
            raise NftGuardError(
                f"{label} changed during replacement; the unexpected object was preserved at {preserved_at}"
            )

        try:
            os.link(
                temporary_name, name,
                src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise NftGuardError(
                f"{label} destination appeared during replacement; before-image preserved at "
                f"{path.with_name(quarantine_name)}"
            ) from exc
        os.fsync(parent_fd)
        published_info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        temporary_info = os.stat(temporary_name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            published_info.st_nlink != 2
            or temporary_info.st_nlink != 2
            or (
                published_info.st_dev, published_info.st_ino,
                stat.S_IFMT(published_info.st_mode), published_info.st_uid,
                stat.S_IMODE(published_info.st_mode),
            ) != prepared_identity
            or (
                temporary_info.st_dev, temporary_info.st_ino,
                stat.S_IFMT(temporary_info.st_mode), temporary_info.st_uid,
                stat.S_IMODE(temporary_info.st_mode),
            ) != prepared_identity
        ):
            raise NftGuardError(
                f"{label} destination changed during replacement; previous state preserved at "
                f"{path.with_name(quarantine_name)}"
            )
        os.unlink(temporary_name, dir_fd=parent_fd)
        temporary_name = ""
        os.fsync(parent_fd)

        final_fd = os.open(name, flags, dir_fd=parent_fd)
        try:
            final_open = os.fstat(final_fd)
            final_bytes = read_descriptor(final_fd)
            final_after = os.fstat(final_fd)
            final_named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            final_identity = (
                final_open.st_dev, final_open.st_ino,
                stat.S_IFMT(final_open.st_mode), final_open.st_uid,
                stat.S_IMODE(final_open.st_mode),
            )
            if (
                final_identity != prepared_identity
                or final_identity != (
                    final_after.st_dev, final_after.st_ino,
                    stat.S_IFMT(final_after.st_mode), final_after.st_uid,
                    stat.S_IMODE(final_after.st_mode),
                )
                or final_identity != (
                    final_named.st_dev, final_named.st_ino,
                    stat.S_IFMT(final_named.st_mode), final_named.st_uid,
                    stat.S_IMODE(final_named.st_mode),
                )
                or not valid(final_named, mode)
                or final_bytes != content
            ):
                raise NftGuardError(
                    f"{label} destination changed after publication; previous state preserved at "
                    f"{path.with_name(quarantine_name)}"
                )
        finally:
            os.close(final_fd)

        quarantined_info = os.stat(quarantine_name, dir_fd=parent_fd, follow_symlinks=False)
        if identity(quarantined_info) != identity(opened):
            raise NftGuardError(
                f"{label} quarantine changed after replacement; previous state preserved at "
                f"{path.with_name(quarantine_name)}"
            )
        os.unlink(quarantine_name, dir_fd=parent_fd)
        quarantined = False
        os.fsync(parent_fd)
    except NftGuardError:
        raise
    except OSError as exc:
        suffix = (
            f"; previous state preserved at {path.with_name(quarantine_name)}"
            if quarantined else ""
        )
        raise NftGuardError(f"cannot safely replace {label} {path}: {exc}{suffix}") from exc
    finally:
        if current_fd >= 0:
            os.close(current_fd)
        if parent_fd >= 0:
            if temporary_name:
                try:
                    os.unlink(temporary_name, dir_fd=parent_fd)
                except OSError:
                    pass
            os.close(parent_fd)

def _restore_disable_state(
    before: NftState,
    *,
    nft_bin: str,
    rules_file: Path,
    hook_file: Path,
    runner: Callable[..., Any],
    temp_dir: Path,
) -> None:
    current = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    if before.table_exists:
        if before.table_text is None:
            raise NftGuardError("pre-disable nftables table snapshot is missing")
        if current.table_exists:
            if current.table_text != before.table_text:
                raise NftGuardError("a different nftables table appeared during rollback; refusing to overwrite it")
        else:
            _apply_nft_batch(
                before.table_text,
                nft_bin=nft_bin,
                runner=runner,
                temp_dir=temp_dir,
            )
    elif current.table_exists:
        raise NftGuardError("an nftables table appeared during rollback; refusing to delete external state")

    for path, existed, content, mode, label in (
        (rules_file, before.rules_file_exists, before.rules_file_bytes, before.rules_file_mode, "RU Guard rules file"),
        (hook_file, before.hook_file_exists, before.hook_file_bytes, before.hook_file_mode, "RU Guard if-up hook"),
    ):
        if existed:
            if content is None or mode is None:
                raise NftGuardError(f"pre-disable backup for {label} is incomplete")
            if path.exists():
                if path.is_symlink() or not path.is_file() or path.read_bytes() != content or stat.S_IMODE(path.stat().st_mode) != mode:
                    raise NftGuardError(f"{label} changed externally during rollback; refusing to overwrite it")
            else:
                _write_atomic(path, content, mode=mode, replace_existing=False)
        elif path.exists():
            raise NftGuardError(f"{label} appeared externally during rollback; refusing to remove it")

    restored = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    if restored != before:
        raise NftGuardError("pre-disable nftables state could not be verified after rollback")


def status_nft_guard(
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    state = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    if state.table_exists:
        status = "ACTIVE"
    elif state.rules_file_exists or state.hook_file_exists:
        status = "RECOVERY_REQUIRED"
    else:
        status = "OFF"
    return {
        "status": status,
        "table": TABLE_KEY,
        "table_exists": state.table_exists,
        "table_owned": state.table_owned,
        "rules_file_exists": state.rules_file_exists,
        "hook_file_exists": state.hook_file_exists,
        "ipv6_policy": "not managed; current RU Guard is IPv4-only",
    }


def preview_nft_guard_disable(
    *,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    state = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
    )
    return {
        "table": TABLE_KEY,
        "changed": state.table_exists or state.rules_file_exists or state.hook_file_exists,
        "table_exists": state.table_exists,
        "table_owned": state.table_owned,
        "rules_file_exists": state.rules_file_exists,
        "hook_file_exists": state.hook_file_exists,
        "scope": "removes only the owned inet rw-guard table and recognized RU Guard persistence files",
        "other_nftables_tables": "preserved",
        "ipv6_policy": "not managed; current RU Guard is IPv4-only",
    }


def _validate_disable_restore_compatibility(
    state: NftState,
    *,
    nft_bin: str,
    rules_file: Path,
    hook_file: Path,
) -> None:
    """Refuse Disable unless the captured state is fully restorable by this code.

    Historical legacy ownership recognition is intentionally broader than the
    current recovery schema. Never create a recovery artifact that the strict
    Restore path will later reject.
    """
    if state.table_exists:
        if not isinstance(state.table_text, str) or OWNER_PREFIX not in state.table_text:
            raise NftGuardError(
                "legacy RU Guard table has no current recovery ownership marker; "
                "Disable is blocked because this version cannot safely restore that legacy snapshot"
            )
        _validate_single_table_snapshot(state.table_text)

    if state.rules_file_exists:
        if not isinstance(state.rules_file_bytes, bytes):
            raise NftGuardError("RU Guard rules snapshot is incomplete; Disable is blocked")
        try:
            rules_text = state.rules_file_bytes.decode("utf-8")
        except UnicodeError as exc:
            raise NftGuardError("RU Guard rules file is not UTF-8; Disable is blocked") from exc
        _validate_single_table_snapshot(rules_text)
        if OWNER_PREFIX not in rules_text:
            raise NftGuardError(
                "legacy RU Guard rules file has no current recovery ownership marker; "
                "Disable is blocked because Restore cannot safely validate it"
            )
        if state.table_text is not None and rules_text != state.table_text:
            raise NftGuardError(
                "live RU Guard table and persistent rules file differ; Disable is blocked"
            )

    if state.hook_file_exists:
        expected_hook = render_ifup_hook(
            nft_bin=nft_bin, rules_file=rules_file
        ).encode("utf-8")
        if state.hook_file_bytes != expected_hook:
            raise NftGuardError(
                "RU Guard if-up hook is not the exact managed hook template; "
                "Disable is blocked because Restore cannot safely validate it"
            )


def apply_nft_guard_disable(
    *,
    confirmed: bool = False,
    nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE,
    hook_file: str | Path = DEFAULT_HOOK_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    state_dir: str | Path = remnawave_api.DEFAULT_STATE_DIR,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    if confirmed is not True:
        raise NftGuardError("nftables RU Guard disable requires explicit confirmation")
    rules_path = Path(rules_file)
    hook_path = Path(hook_file)
    before = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=runner,
        include_table_handle=True,
    )
    if not (before.table_exists or before.rules_file_exists or before.hook_file_exists):
        return {
            **preview_nft_guard_disable(
                nft_bin=nft_bin,
                rules_file=rules_path,
                hook_file=hook_path,
                runner=runner,
            ),
            "disabled": False,
            "reason": "already_disabled",
        }

    latest = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=runner,
        include_table_handle=True,
    )
    if latest != before or latest.table_handle != before.table_handle:
        raise NftGuardError("nftables table or persistence files changed before disable; no changes were made")

    # Disable is allowed only if the paired strict Restore implementation can
    # validate every byte of the captured table/rules/hook snapshot.
    _validate_disable_restore_compatibility(
        before,
        nft_bin=nft_bin,
        rules_file=rules_path,
        hook_file=hook_path,
    )

    backup = _backup_disable_state(Path(backup_dir), before)
    temp_dir = Path(state_dir) / "routing" / "staging"

    # The backup write creates a window in which another administrator or
    # process can replace the same-named table. Re-read immediately before
    # deletion and require the exact original table content and ownership.
    # allow_foreign_table=True is inspection-only here: a foreign replacement
    # must be observed and rejected, never treated as an owned deletion target.
    if before.table_exists:
        before_delete = inspect_nft_state(
            nft_bin=nft_bin,
            rules_file=rules_path,
            hook_file=hook_path,
            runner=runner,
            allow_foreign_table=True,
            include_table_handle=True,
        )
        if (
            not before_delete.table_exists
            or not before_delete.table_owned
            or before_delete.table_text != before.table_text
            or before_delete.table_handle != before.table_handle
        ):
            raise NftGuardError(
                "live nftables table changed after disable backup; refusing to delete the table. "
                f"Recovery snapshot: {backup}"
            )

    try:
        if before.table_exists:
            if before.table_handle is None:
                raise NftGuardError("pre-disable nftables table handle is missing; refusing name-based deletion")
            # Delete the exact kernel object observed above. If another process
            # replaces the same-named table after inspection, the new object has
            # a different handle and is not affected by this command.
            _run(
                runner,
                [nft_bin, "delete", "table", TABLE_FAMILY, "handle", str(before.table_handle)],
            )
        if before.rules_file_exists:
            if before.rules_file_bytes is None or before.rules_file_mode is None:
                raise NftGuardError("pre-disable RU Guard rules file snapshot is incomplete")
            _remove_managed_file(
                rules_path,
                expected=before.rules_file_bytes,
                expected_mode=before.rules_file_mode,
                label="RU Guard rules file",
            )
        if before.hook_file_exists:
            if before.hook_file_bytes is None or before.hook_file_mode is None:
                raise NftGuardError("pre-disable RU Guard hook snapshot is incomplete")
            _remove_managed_file(
                hook_path,
                expected=before.hook_file_bytes,
                expected_mode=before.hook_file_mode,
                label="RU Guard if-up hook",
            )

        after = inspect_nft_state(
            nft_bin=nft_bin,
            rules_file=rules_path,
            hook_file=hook_path,
            runner=runner,
        )
        if after.table_exists or after.rules_file_exists or after.hook_file_exists:
            raise NftGuardError("RU Guard disable read-back found remaining managed state")
    except Exception as original:  # noqa: BLE001 - compensate live and persistent state
        try:
            _restore_disable_state(
                before,
                nft_bin=nft_bin,
                rules_file=rules_path,
                hook_file=hook_path,
                runner=runner,
                temp_dir=temp_dir,
            )
        except Exception as rollback_error:  # noqa: BLE001
            raise NftGuardError(
                f"nftables RU Guard disable failed and rollback was incomplete: {rollback_error}. "
                f"Recovery backup: {backup}"
            ) from original
        raise NftGuardError(
            f"nftables RU Guard disable failed; previous state was restored. "
            f"Recovery backup: {backup}. Cause: {original}"
        ) from original

    return {
        **preview_nft_guard_disable(
            nft_bin=nft_bin,
            rules_file=rules_path,
            hook_file=hook_path,
            runner=runner,
        ),
        "disabled": True,
        "backup": str(backup),
    }



def _validate_single_table_snapshot(table_text: str) -> None:
    """Reject backup payloads that contain nft commands outside one owned table."""
    prefix = f"table {TABLE_FAMILY} {TABLE_NAME}"
    declaration = table_text.lstrip()
    if not declaration.startswith(prefix):
        raise NftGuardError("recovery backup must contain one RU Guard table declaration")
    suffix = declaration[len(prefix):]
    if suffix and not (suffix[0].isspace() or suffix[0] == "{"):
        raise NftGuardError("recovery backup has an invalid nftables table name")
    depth = 0
    quoted = False
    escaped = False
    comment = False
    opened = False
    closed_at: int | None = None
    for index, char in enumerate(table_text):
        if comment:
            if char == "\n":
                comment = False
            continue
        if quoted:
            if escaped:
                escaped = False
            elif ord(char) == 92:
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char == "#":
            comment = True
        elif char == "{":
            depth += 1
            opened = True
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise NftGuardError("recovery backup has unbalanced nftables braces")
            if opened and depth == 0:
                closed_at = index
                break
    if quoted or not opened or depth != 0 or closed_at is None:
        raise NftGuardError("recovery backup has an incomplete nftables table")
    if table_text[closed_at + 1:].strip():
        raise NftGuardError("recovery backup contains nft commands outside the RU Guard table")


def _load_disable_backup(path: str | Path) -> NftState:
    """Load a private, regular recovery snapshot without following path substitutions."""
    backup_path = Path(path)
    for component in (backup_path, *backup_path.parents):
        if component.is_symlink():
            raise NftGuardError(f"symlink in recovery backup path: {component}")

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(backup_path, flags)
    except OSError as exc:
        raise NftGuardError(f"cannot safely open recovery backup: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_size > 2 * MAX_BACKUP_TABLE_BYTES
        ):
            raise NftGuardError(
                "recovery backup must be a private 0600 regular file owned by the current operator and no larger than 128 MiB"
            )
        chunks = []
        remaining = 2 * MAX_BACKUP_TABLE_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > 2 * MAX_BACKUP_TABLE_BYTES:
            raise NftGuardError("recovery backup is too large")
        after = os.stat(backup_path, follow_symlinks=False)
        if (after.st_dev, after.st_ino) != (info.st_dev, info.st_ino):
            raise NftGuardError("recovery backup path changed while it was being read")
        document = json.loads(raw.decode("utf-8"))
    except NftGuardError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise NftGuardError(f"cannot read recovery backup: {exc}") from exc
    finally:
        os.close(descriptor)

    if not isinstance(document, dict) or document.get("schema_version") != 1 or document.get("kind") != "server-deployment-nft-ru-guard-disable":
        raise NftGuardError("unsupported recovery backup schema or kind")

    def decode_file(data_key: str, exists_key: str, mode_key: str, label: str):
        exists = document.get(exists_key)
        encoded = document.get(data_key)
        mode = document.get(mode_key)
        if not isinstance(exists, bool):
            raise NftGuardError(f"invalid {label} existence flag in recovery backup")
        if not exists:
            if encoded is not None or mode is not None:
                raise NftGuardError(f"unexpected {label} data for an absent file")
            return False, None, None
        if not isinstance(encoded, str) or not isinstance(mode, int) or isinstance(mode, bool) or not 0 <= mode <= 0o777:
            raise NftGuardError(f"invalid {label} content or mode in recovery backup")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise NftGuardError(f"invalid base64 for {label} in recovery backup") from exc
        if len(content) > 16 * 1024 * 1024:
            raise NftGuardError(f"{label} in recovery backup is too large")
        return True, content, mode

    table_exists = document.get("table_existed")
    encoded_table = document.get("table_text_base64")
    if not isinstance(table_exists, bool):
        raise NftGuardError("invalid nftables table existence flag in recovery backup")
    table_text = None
    if table_exists:
        if not isinstance(encoded_table, str):
            raise NftGuardError("recovery backup is missing the previous nftables table")
        try:
            table_bytes = base64.b64decode(encoded_table, validate=True)
            if len(table_bytes) > MAX_BACKUP_TABLE_BYTES:
                raise NftGuardError("recovery backup nftables table is too large")
            table_text = table_bytes.decode("utf-8")
        except (ValueError, UnicodeError, base64.binascii.Error) as exc:
            raise NftGuardError("invalid nftables table data in recovery backup") from exc
        _validate_single_table_snapshot(table_text)
        if OWNER_PREFIX not in table_text:
            raise NftGuardError("backup table lacks the expected RU Guard ownership marker")
    elif encoded_table is not None:
        raise NftGuardError("unexpected nftables table data in recovery backup")

    rules = decode_file("rules_file_base64", "rules_file_existed", "rules_file_mode", "rules file")
    hook = decode_file("hook_file_base64", "hook_file_existed", "hook_file_mode", "if-up hook")
    if rules[0]:
        try:
            rules_text = rules[1].decode("utf-8")
        except UnicodeError as exc:
            raise NftGuardError("recovery backup RU Guard rules file is not UTF-8") from exc
        _validate_single_table_snapshot(rules_text)
        if OWNER_PREFIX not in rules_text:
            raise NftGuardError("recovery backup rules file lacks the RU Guard ownership marker")
        if table_text is not None and rules_text != table_text:
            raise NftGuardError("recovery backup live table and persistent rules file do not match")
    return NftState(
        table_exists=table_exists, table_text=table_text, table_owned=table_exists,
        rules_file_exists=rules[0], rules_file_bytes=rules[1], rules_file_mode=rules[2],
        hook_file_exists=hook[0], hook_file_bytes=hook[1], hook_file_mode=hook[2],
    )

def preview_nft_guard_restore(
    backup: str | Path, *, nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE, hook_file: str | Path = DEFAULT_HOOK_FILE,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    target = _load_disable_backup(backup)
    if target.hook_file_exists:
        expected_hook = render_ifup_hook(nft_bin=nft_bin, rules_file=rules_file).encode("utf-8")
        if target.hook_file_bytes != expected_hook:
            raise NftGuardError("recovery backup if-up hook does not match the managed RU Guard hook")
    # Preview must be able to report a foreign same-name table as a conflict.
    # Mutating paths keep the default fail-closed inspection behavior.
    current = inspect_nft_state(
        nft_bin=nft_bin, rules_file=rules_file, hook_file=hook_file,
        runner=runner, allow_foreign_table=True,
    )
    conflicts: list[str] = []
    if current.table_exists and not current.table_owned:
        conflicts.append("inet rw-guard is currently owned by an external component")
    elif target.table_exists:
        if current.table_exists and current.table_text != target.table_text:
            conflicts.append("a different inet rw-guard table currently exists")
    elif current.table_exists:
        conflicts.append("an inet rw-guard table appeared after the backup was created")
    for path, existed, content, mode, label in (
        (Path(rules_file), target.rules_file_exists, target.rules_file_bytes, target.rules_file_mode, "RU Guard rules file"),
        (Path(hook_file), target.hook_file_exists, target.hook_file_bytes, target.hook_file_mode, "RU Guard if-up hook"),
    ):
        if path.exists() or path.is_symlink():
            if not existed:
                conflicts.append(f"{label} appeared after the backup was created")
            elif path.is_symlink() or not path.is_file() or path.read_bytes() != content or stat.S_IMODE(path.stat().st_mode) != mode:
                conflicts.append(f"{label} differs from the recovery snapshot")
    return {
        "backup": str(backup), "table": TABLE_KEY,
        "current_status": (
            "UNKNOWN" if current.table_exists and not current.table_owned
            else status_nft_guard(
                nft_bin=nft_bin, rules_file=rules_file, hook_file=hook_file, runner=runner
            )["status"]
        ),
        "restore_table": target.table_exists, "restore_rules_file": target.rules_file_exists,
        "restore_hook_file": target.hook_file_exists,
        "can_restore_without_overwriting_external_state": not conflicts,
        "conflicts": conflicts,
        "scope": "restores only the inet rw-guard table and RU Guard persistence files",
    }



def _rollback_restore_attempt(
    before: NftState,
    target: NftState,
    *,
    nft_bin: str,
    rules_file: Path,
    hook_file: Path,
    runner: Callable[..., Any],
    temp_dir: Path,
) -> None:
    """Undo restore output without deleting a table that replaced our object."""
    current = inspect_nft_state(
        nft_bin=nft_bin,
        rules_file=rules_file,
        hook_file=hook_file,
        runner=runner,
        allow_foreign_table=True,
        include_table_handle=True,
    )
    if before.table_exists:
        # Restore preview only permits an identical pre-existing table. A
        # replacement, even one with the same name/content, is not ours to edit.
        if (
            not current.table_exists
            or not current.table_owned
            or current.table_text != before.table_text
            or current.table_handle != before.table_handle
        ):
            raise NftGuardError(
                "pre-existing nftables table changed independently during recovery rollback"
            )
    elif not current.table_exists:
        pass
    elif target.table_exists and current.table_owned and current.table_text == target.table_text:
        if current.table_handle is None:
            raise NftGuardError("restored nftables table handle is unavailable; refusing name-based rollback")
        latest = inspect_nft_state(
            nft_bin=nft_bin,
            rules_file=rules_file,
            hook_file=hook_file,
            runner=runner,
            allow_foreign_table=True,
            include_table_handle=True,
        )
        if (
            not latest.table_exists
            or not latest.table_owned
            or latest.table_text != target.table_text
            or latest.table_handle != current.table_handle
        ):
            raise NftGuardError(
                "restored nftables table was replaced before rollback; refusing to delete the replacement"
            )
        _run(
            runner,
            [nft_bin, "delete", "table", TABLE_FAMILY, "handle", str(current.table_handle)],
        )
        after_delete = inspect_nft_state(
            nft_bin=nft_bin,
            rules_file=rules_file,
            hook_file=hook_file,
            runner=runner,
            allow_foreign_table=True,
        )
        if after_delete.table_exists:
            raise NftGuardError(
                "another nftables table appeared during recovery rollback; it was left untouched"
            )
    else:
        raise NftGuardError("refusing to remove an nftables table not created by this recovery")

    for path, existed, content, mode, target_existed, target_content, target_mode, label in (
        (rules_file, before.rules_file_exists, before.rules_file_bytes, before.rules_file_mode,
         target.rules_file_exists, target.rules_file_bytes, target.rules_file_mode, "RU Guard rules file"),
        (hook_file, before.hook_file_exists, before.hook_file_bytes, before.hook_file_mode,
         target.hook_file_exists, target.hook_file_bytes, target.hook_file_mode, "RU Guard if-up hook"),
    ):
        if path.is_symlink():
            raise NftGuardError(f"symlink appeared during recovery rollback: {path}")
        if existed:
            if content is None or mode is None:
                raise NftGuardError(f"pre-recovery snapshot for {label} is incomplete")
            if path.is_file() and path.read_bytes() == content and stat.S_IMODE(path.stat().st_mode) == mode:
                continue
            if target_existed and path.is_file() and path.read_bytes() == target_content and stat.S_IMODE(path.stat().st_mode) == target_mode:
                _replace_managed_file(
                    path,
                    expected_current=target_content,
                    expected_current_mode=target_mode,
                    content=content,
                    mode=mode,
                    label=label,
                )
                continue
            raise NftGuardError(f"{label} changed independently during recovery rollback")
        if not path.exists():
            continue
        if target_existed and path.is_file() and path.read_bytes() == target_content and target_content is not None and target_mode is not None and stat.S_IMODE(path.stat().st_mode) == target_mode:
            _remove_managed_file(
                path, expected=target_content, expected_mode=target_mode, label=label
            )
            continue
        raise NftGuardError(f"refusing to remove {label} not created by this recovery")

    if inspect_nft_state(
        nft_bin=nft_bin, rules_file=rules_file, hook_file=hook_file, runner=runner
    ) != before:
        raise NftGuardError("pre-recovery state read-back failed after rollback")

def restore_nft_guard_backup(
    backup: str | Path, *, confirmed: bool = False, nft_bin: str = DEFAULT_NFT_BIN,
    rules_file: str | Path = DEFAULT_RULES_FILE, hook_file: str | Path = DEFAULT_HOOK_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    state_dir: str | Path = remnawave_api.DEFAULT_STATE_DIR,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    if confirmed is not True:
        raise NftGuardError("nftables RU Guard recovery requires explicit confirmation")
    target = _load_disable_backup(backup)
    preview = preview_nft_guard_restore(backup, nft_bin=nft_bin, rules_file=rules_file, hook_file=hook_file, runner=runner)
    if not preview["can_restore_without_overwriting_external_state"]:
        raise NftGuardError("recovery refused due to external-state conflicts: " + "; ".join(preview["conflicts"]))

    rules_path, hook_path = Path(rules_file), Path(hook_file)
    current = inspect_nft_state(
        nft_bin=nft_bin, rules_file=rules_path, hook_file=hook_path, runner=runner,
        allow_foreign_table=True, include_table_handle=True,
    )
    if current.table_exists and not current.table_owned:
        raise NftGuardError("recovery refused because inet rw-guard is owned by an external component")
    if target.table_exists:
        if current.table_exists and current.table_text != target.table_text:
            raise NftGuardError("nftables table changed after restore preview; no changes were made")
    elif current.table_exists:
        raise NftGuardError("an nftables table appeared after the recovery backup; no changes were made")
    for path, present, wanted, actual, expected, actual_mode, expected_mode, label in (
        (rules_path, current.rules_file_exists, target.rules_file_exists,
         current.rules_file_bytes, target.rules_file_bytes,
         current.rules_file_mode, target.rules_file_mode, "RU Guard rules file"),
        (hook_path, current.hook_file_exists, target.hook_file_exists,
         current.hook_file_bytes, target.hook_file_bytes,
         current.hook_file_mode, target.hook_file_mode, "RU Guard if-up hook"),
    ):
        path_present = present or path.is_symlink()
        if path_present and not wanted:
            raise NftGuardError(f"{label} appeared after restore preview; no changes were made")
        # A missing destination is the normal post-Disable state and is safe
        # to recreate. An existing destination must still match the exact
        # recovery snapshot to avoid overwriting an external modification.
        if path_present and (
            path.is_symlink()
            or not path.is_file()
            or actual != expected
            or actual_mode != expected_mode
        ):
            raise NftGuardError(f"{label} changed after restore preview; no changes were made")
    rollback_backup = _backup_disable_state(Path(backup_dir), current)
    temp_dir = Path(state_dir) / "routing" / "staging"
    try:
        _restore_disable_state(
            target, nft_bin=nft_bin, rules_file=rules_path, hook_file=hook_path,
            runner=runner, temp_dir=temp_dir,
        )
        restored = inspect_nft_state(nft_bin=nft_bin, rules_file=rules_path, hook_file=hook_path, runner=runner)
        if restored != target:
            raise NftGuardError("recovery read-back did not match the saved nftables state")
    except Exception as original:  # noqa: BLE001 - restore the pre-recovery state on partial failure
        try:
            _rollback_restore_attempt(
                current, target, nft_bin=nft_bin, rules_file=rules_path,
                hook_file=hook_path, runner=runner, temp_dir=temp_dir,
            )
        except Exception as rollback_error:  # noqa: BLE001
            raise NftGuardError(
                f"recovery failed and pre-recovery rollback was incomplete: {rollback_error}. "
                f"Pre-recovery snapshot: {rollback_backup}"
            ) from original
        raise NftGuardError(
            f"recovery failed; pre-recovery state was restored. Snapshot: {rollback_backup}. Cause: {original}"
        ) from original
    return {
        **preview, "restored": True, "pre_recovery_snapshot": str(rollback_backup),
        "status_after_restore": status_nft_guard(nft_bin=nft_bin, rules_file=rules_path, hook_file=hook_path, runner=runner)["status"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Manage the transactional host-wide nftables RU Guard.",
        "Управление транзакционной защитой nftables RU Guard для всего хоста.",
    ))
    parser.add_argument(
        "action",
        choices=("status", "preview", "apply", "disable-preview", "disable", "restore-preview", "restore"),
    )
    parser.add_argument("--ru-zone", default=str(DEFAULT_ZONE_FILE))
    parser.add_argument("--nft-bin", default=DEFAULT_NFT_BIN)
    parser.add_argument("--rules-file", default=str(DEFAULT_RULES_FILE))
    parser.add_argument("--hook-file", default=str(DEFAULT_HOOK_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    parser.add_argument("--state-dir", default=str(remnawave_api.DEFAULT_STATE_DIR))
    parser.add_argument("--backup", help="disable-recovery backup path for restore actions")
    args = parser.parse_args(argv)
    try:
        if args.action == "status":
            result = status_nft_guard(
                nft_bin=args.nft_bin, rules_file=args.rules_file, hook_file=args.hook_file,
            )
        elif args.action == "preview":
            result = preview_nft_guard(
                args.ru_zone, nft_bin=args.nft_bin,
                rules_file=args.rules_file, hook_file=args.hook_file,
            )
        elif args.action == "disable-preview":
            result = preview_nft_guard_disable(
                nft_bin=args.nft_bin, rules_file=args.rules_file, hook_file=args.hook_file,
            )
        elif args.action == "restore-preview":
            if not args.backup:
                raise NftGuardError("--backup is required for restore-preview")
            result = preview_nft_guard_restore(
                args.backup, nft_bin=args.nft_bin,
                rules_file=args.rules_file, hook_file=args.hook_file,
            )
        else:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise NftGuardError(_operator_text(
                    "mutating nftables Guard actions require an interactive TTY.",
                    "Для изменения nftables Guard требуется интерактивный терминал.",
                ))
            if hasattr(os, "geteuid") and os.geteuid() != 0:
                raise NftGuardError(_operator_text(
                    "nftables Guard actions must run as root.",
                    "Для изменения nftables Guard требуются права root.",
                ))
            if args.action == "restore":
                if not args.backup:
                    raise NftGuardError("--backup is required for restore")
                print(_operator_text(
                    "This restores the saved RU Guard table and persistence files.",
                    "Будут восстановлены сохранённая таблица RU Guard и файлы автозапуска.",
                ))
                print(_operator_text(
                    "Conflicting external nftables state is never overwritten.",
                    "Конфликтующее внешнее состояние nftables не перезаписывается.",
                ))
                expected = "RESTORE"
                prompt = _operator_text("Type RESTORE to continue: ", "Введи RESTORE для продолжения: ")
            elif args.action == "apply":
                print(_operator_text(
                    "This will replace only the owned inet rw-guard table.",
                    "Будет заменена только принадлежащая Server Deployment таблица inet rw-guard.",
                ))
                print(_operator_text(
                    "The candidate is kernel-tested in an isolated network namespace when available; the live batch is syntax-checked, backed up and rollback-protected.",
                    "Кандидат проверяется в изолированном сетевом пространстве имён, если оно доступно; live-пакет проверяется, резервируется и защищён откатом.",
                ))
                expected = "APPLY"
                prompt = _operator_text("Type APPLY to continue: ", "Введи APPLY для продолжения: ")
            else:
                print(_operator_text(
                    "This removes only the owned inet rw-guard table and recognized persistence files.",
                    "Будут удалены только собственная таблица inet rw-guard и распознанные файлы её сохранения.",
                ))
                print(_operator_text(
                    "Other nftables tables and unrelated firewall rules are preserved.",
                    "Остальные таблицы nftables и несвязанные правила firewall сохраняются.",
                ))
                expected = "DISABLE"
                prompt = _operator_text("Type DISABLE to continue: ", "Введи DISABLE для продолжения: ")
            try:
                answer = input(prompt).strip()
            except KeyboardInterrupt:
                print(file=sys.stderr)
                print(_operator_text(
                    "Cancelled before confirmation; no changes were applied.",
                    "Отменено до подтверждения; изменения не применялись.",
                ), file=sys.stderr)
                return 130
            if args.action == "restore":
                result = restore_nft_guard_backup(
                    args.backup, confirmed=(answer == expected),
                    nft_bin=args.nft_bin, rules_file=args.rules_file,
                    hook_file=args.hook_file, backup_dir=args.backup_dir,
                    state_dir=args.state_dir,
                )
            elif args.action == "apply":
                result = apply_nft_guard(
                    args.ru_zone, confirmed=(answer == expected),
                    nft_bin=args.nft_bin, rules_file=args.rules_file,
                    hook_file=args.hook_file, backup_dir=args.backup_dir,
                    state_dir=args.state_dir,
                )
            else:
                result = apply_nft_guard_disable(
                    confirmed=(answer == expected),
                    nft_bin=args.nft_bin, rules_file=args.rules_file,
                    hook_file=args.hook_file, backup_dir=args.backup_dir,
                    state_dir=args.state_dir,
                )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (NftGuardError, ServerGuardError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
