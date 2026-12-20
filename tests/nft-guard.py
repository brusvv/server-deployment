#!/usr/bin/env python3
"""Fixture/fault-injection tests for transactional nftables RU Guard."""
from __future__ import annotations

import base64
import io
import ipaddress
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.nft_guard import (  # noqa: E402
    DEFAULT_NFT_BIN,
    NftGuardError,
    OWNER_PREFIX,
    TABLE_FAMILY,
    TABLE_NAME,
    apply_nft_guard,
    build_nft_plan,
    inspect_nft_state,
    preview_nft_guard,
    render_ifup_hook,
    render_nft_table,
)
import routing.nft_guard as nft_guard_cli  # noqa: E402



# Ctrl+C at the typed APPLY prompt exits cleanly and does not touch nftables.
class _InteractiveBuffer(io.StringIO):
    def isatty(self):
        return True


_cancel_stdout = _InteractiveBuffer()
_cancel_stderr = io.StringIO()
with patch.dict(nft_guard_cli.os.environ, {"SD_LANGUAGE": "en"}), patch("sys.stdin", _InteractiveBuffer()), patch("sys.stdout", _cancel_stdout), patch("sys.stderr", _cancel_stderr), patch("builtins.input", side_effect=KeyboardInterrupt), patch("os.geteuid", return_value=0):
    cancel_code = nft_guard_cli.main(["apply"])
assert cancel_code == 130
assert "Cancelled before confirmation; no changes were applied." in _cancel_stderr.getvalue()
assert "Traceback" not in _cancel_stderr.getvalue()


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


def write_zone(path: Path, count: int = 1100) -> None:
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, count + 1)
    ]
    path.write_text("# test RU zone\n" + "\n".join(rows) + "\n", encoding="utf-8")


class FakeNft:
    def __init__(self):
        self.table_text: str | None = None
        self.commands: list[list[str]] = []
        self.fail_check = False
        self.fail_after_apply = False
        self.fail_restore = False
        self.external_edit_on_readback = False
        self.apply_count = 0

    def _result(self, stdout: str = "", stderr: str = "", code: int = 0):
        return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=code)

    def __call__(self, command, **kwargs):
        self.commands.append(list(command))
        args = command[1:]

        if args == ["-j", "list", "tables"]:
            tables = []
            if self.table_text is not None:
                tables.append({"table": {"family": TABLE_FAMILY, "name": TABLE_NAME}})
            tables.append({"table": {"family": "inet", "name": "operator-table"}})
            return self._result(json.dumps({"nftables": tables}))

        if args == ["-s", "list", "table", TABLE_FAMILY, TABLE_NAME]:
            if self.table_text is None:
                return self._result(stderr="No such file or directory", code=1)
            if self.external_edit_on_readback and self.apply_count:
                self.table_text = (
                    "table inet rw-guard {\n"
                    '  comment "operator-managed newer state"\n'
                    "  chain input { type filter hook input priority 0; policy accept; }\n"
                    "}\n"
                )
                self.external_edit_on_readback = False
            return self._result(self.table_text)

        if args == ["delete", "table", TABLE_FAMILY, TABLE_NAME]:
            if self.fail_restore and self.apply_count:
                return self._result(stderr="simulated external restore conflict", code=1)
            self.table_text = None
            return self._result()

        if len(args) == 3 and args[0] == "-c" and args[1] == "-f":
            batch = Path(args[2]).read_text(encoding="utf-8")
            if self.fail_check:
                return self._result(stderr="simulated nft syntax error", code=1)
            if not batch.strip():
                return self._result(stderr="empty batch", code=1)
            return self._result()

        if len(args) == 2 and args[0] == "-f":
            batch = Path(args[1]).read_text(encoding="utf-8")
            self.apply_count += 1
            if batch.startswith("delete table inet rw-guard\n"):
                self.table_text = None
                batch = batch[len("delete table inet rw-guard\n"):]
            if batch.lstrip().startswith("table inet rw-guard"):
                self.table_text = batch
            elif batch.strip() == "":
                return self._result(stderr="empty table batch", code=1)
            else:
                return self._result(stderr="unrecognized ruleset batch", code=1)
            if self.fail_after_apply and self.apply_count == 1:
                return self._result(stderr="simulated connection reset after kernel commit", code=1)
            if self.fail_restore and self.apply_count > 1:
                return self._result(stderr="simulated restore failure", code=1)
            return self._result()

        return self._result(stderr="unsupported fake nft command: " + " ".join(args), code=1)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    fake = FakeNft()
    rules_path = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook_path = root / "etc" / "network" / "if-up.d" / "ru-guard"

    plan = build_nft_plan(
        zone_path,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=fake,
    )
    assert plan.changed is True
    assert plan.current.table_exists is False
    assert plan.current.table_owned is False
    assert "table inet rw-guard {" in plan.table_text
    assert OWNER_PREFIX in plan.table_text
    assert "type ipv4_addr" in plan.table_text
    assert "flags interval" in plan.table_text
    assert "auto-merge" in plan.table_text
    assert "chain output" in plan.table_text and "hook output" in plan.table_text
    assert "chain forward" in plan.table_text and "hook forward" in plan.table_text
    assert plan.table_text.count("ct state new ip daddr @ru4 counter drop") == 2
    assert "ip6" not in plan.table_text
    assert "chain input" not in plan.table_text
    assert "hook input" not in plan.table_text
    assert "chain input" not in plan.hook_text
    assert "hook input" not in plan.hook_text
    assert "ip6" not in plan.hook_text
    assert "icmpv6" not in plan.table_text.lower()

    hook = render_ifup_hook(
        nft_bin="/usr/sbin/nft",
        rules_file=rules_path,
    )
    assert "set -eu" in hook
    assert '"$NFT" -c -f' in hook
    assert '"$NFT" -f' in hook
    assert 'case "$CURRENT" in' in hook
    assert "server-deployment:ru-guard:v1" in hook
    assert "printf '%s\\n' 'delete table inet rw-guard'" in hook
    assert "|| true" not in hook

    # Preview is read-only and refuses a truncated/incomplete zone before nft.
    before_commands = len(fake.commands)
    preview = preview_nft_guard(
        zone_path,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=fake,
    )
    assert preview["changed"] is True
    assert preview["zone"]["unique_ipv4_networks"] == 1100
    assert preview["ipv6_policy"].startswith("not managed")
    assert len(fake.commands) > before_commands
    short_zone = root / "short.zone"
    write_zone(short_zone, 50)
    before_short = len(fake.commands)
    raises(
        NftGuardError,
        preview_nft_guard,
        short_zone,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=fake,
    )
    assert len(fake.commands) == before_short

    # A same-name foreign table is never replaced.
    foreign = FakeNft()
    foreign.table_text = (
        "table inet rw-guard {\n"
        '  comment "operator-owned"\n'
        "  chain input { type filter hook input priority 0; policy accept; }\n"
        "}\n"
    )
    raises(
        NftGuardError,
        build_nft_plan,
        zone_path,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=root / "foreign.nft",
        hook_file=root / "foreign-hook",
        runner=foreign,
    )
    assert not any("-f" in command for command in foreign.commands)

    # Unknown persistent files at managed paths are also protected.
    rules_path.parent.mkdir(parents=True)
    rules_path.write_text("flush ruleset\n", encoding="utf-8")
    hostile = FakeNft()
    raises(
        NftGuardError,
        build_nft_plan,
        zone_path,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules_path,
        hook_file=hook_path,
        runner=hostile,
    )
    assert not any("-f" in command for command in hostile.commands)
    rules_path.unlink()

# Successful apply: syntax-check precedes live apply, owned table and two
# persistent files are written, private backup is complete, read-back passes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    result = apply_nft_guard(
        zone,
        confirmed=True,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        backup_dir=backups,
        state_dir=root / "state",
        runner=fake,
    )
    assert result["applied"] is True
    assert result["table"] == "inet rw-guard"
    assert rules.is_file() and hook.is_file()
    assert stat.S_IMODE(rules.stat().st_mode) == 0o644
    assert stat.S_IMODE(hook.stat().st_mode) == 0o755
    assert stat.S_IMODE(rules.parent.stat().st_mode) == 0o755
    assert "server-deployment:ru-guard:v1" in rules.read_text(encoding="utf-8")
    assert "case \"$CURRENT\" in" in hook.read_text(encoding="utf-8")
    backup = Path(result["backup"])
    assert backup.is_file()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert saved["table_existed"] is False
    assert saved["rules_file_existed"] is False
    assert saved["hook_file_existed"] is False
    assert fake.table_text is not None and OWNER_PREFIX in fake.table_text
    commands = [" ".join(command[1:]) for command in fake.commands]
    # The first nft file invocation is always a syntax check, then its apply.
    file_commands = [
        command for command in fake.commands
        if len(command) >= 3 and command[1] in {"-c", "-f"}
    ]
    assert [command[1] for command in file_commands[:2]] == ["-c", "-f"]

    # Reapplying an unchanged zone hash is idempotent and does not execute nft -f.
    count_before = len([command for command in fake.commands if "-f" in command])
    again = apply_nft_guard(
        zone,
        confirmed=True,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        backup_dir=backups,
        state_dir=root / "state",
        runner=fake,
    )
    count_after = len([command for command in fake.commands if "-f" in command])
    assert again["applied"] is False
    assert again["reason"] == "already_current"
    assert count_after == count_before

# If only the persistent hook is missing, restore the hook without replacing
# the already-correct live table (and therefore without resetting counters).
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    first = apply_nft_guard(
        zone,
        confirmed=True,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        backup_dir=backups,
        state_dir=root / "state",
        runner=fake,
    )
    assert first["applied"] is True
    live_batch_count = fake.apply_count
    hook.unlink()
    plan = build_nft_plan(
        zone,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        runner=fake,
    )
    assert plan.table_changed is False
    assert plan.rules_file_changed is False
    assert plan.hook_file_changed is True
    restored = apply_nft_guard(
        zone,
        confirmed=True,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        backup_dir=backups,
        state_dir=root / "state",
        runner=fake,
    )
    assert restored["applied"] is True
    assert hook.is_file()
    assert fake.apply_count == live_batch_count  # no nft -f, no counter reset

# Preflight syntax failure changes neither persistent files nor live nftables.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    fake.fail_check = True
    rules = root / "rules" / "ru-guard.nft"
    hook = root / "hook" / "ru-guard"
    try:
        apply_nft_guard(
            zone,
            confirmed=True,
            nft_bin=DEFAULT_NFT_BIN,
            rules_file=rules,
            hook_file=hook,
            backup_dir=root / "backups",
            state_dir=root / "state",
            runner=fake,
        )
    except NftGuardError as exc:
        assert "syntax error" in str(exc)
    else:
        raise AssertionError("invalid nft batch passed syntax preflight")
    assert fake.table_text is None
    assert not rules.exists() and not hook.exists()

# Ambiguous nft timeout after kernel commit: remove only our new table and
# restore the previous persistent files (none in this fixture).
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    fake.fail_after_apply = True
    rules = root / "rules" / "ru-guard.nft"
    hook = root / "hook" / "ru-guard"
    try:
        apply_nft_guard(
            zone,
            confirmed=True,
            nft_bin=DEFAULT_NFT_BIN,
            rules_file=rules,
            hook_file=hook,
            backup_dir=root / "backups",
            state_dir=root / "state",
            runner=fake,
        )
    except NftGuardError as exc:
        assert "prior table and files were restored" in str(exc)
    else:
        raise AssertionError("ambiguous nft apply failure was swallowed")
    assert fake.table_text is None
    assert not rules.exists() and not hook.exists()

# A correct hook body with the wrong mode must be repaired without replacing
# the already-current live table or resetting counters.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "rules" / "ru-guard.nft"
    hook = root / "hook" / "ru-guard"
    first = apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
    )
    assert first["applied"] is True
    live_apply_count = fake.apply_count
    hook.chmod(0o644)
    plan = build_nft_plan(
        zone, nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake
    )
    assert plan.table_changed is False
    assert plan.rules_file_changed is False
    assert plan.hook_file_changed is True
    second = apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
    )
    assert second["applied"] is True
    assert stat.S_IMODE(hook.stat().st_mode) == 0o755
    assert fake.apply_count == live_apply_count  # the kernel table was not reloaded

# Existing exact legacy table is owned and can be migrated; the old files are
# restored when a later read-back fails.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    old_table = (
        "table inet rw-guard {\n"
        "  set ru4 { type ipv4_addr; flags interval; auto-merge; }\n"
        "  chain output { type filter hook output priority 0; policy accept; ct state new ip daddr @ru4 counter drop; }\n"
        "  chain forward { type filter hook forward priority 0; policy accept; ct state new ip daddr @ru4 counter drop; }\n"
        "}\n"
    )
    fake = FakeNft()
    fake.table_text = old_table
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    rules.parent.mkdir(parents=True)
    hook.parent.mkdir(parents=True)
    old_rules = old_table.encode()
    old_hook = b"#!/bin/sh\n# ru-guard.nft old hook\n"
    rules.write_bytes(old_rules)
    rules.chmod(0o600)
    hook.write_bytes(old_hook)
    hook.chmod(0o700)
    original_commands = list(fake.commands)
    result = apply_nft_guard(
        zone,
        confirmed=True,
        nft_bin=DEFAULT_NFT_BIN,
        rules_file=rules,
        hook_file=hook,
        backup_dir=root / "backups",
        state_dir=root / "state",
        runner=fake,
    )
    assert result["applied"] is True
    assert fake.table_text is not None and OWNER_PREFIX in fake.table_text
    assert result["backup"]
    saved = json.loads(Path(result["backup"]).read_text(encoding="utf-8"))
    assert base64.b64decode(saved["rules_file_base64"]) == old_rules
    assert base64.b64decode(saved["hook_file_base64"]) == old_hook
    assert saved["rules_file_mode"] == 0o600
    assert saved["hook_file_mode"] == 0o700

# A changed/unknown table after an ambiguous apply is not overwritten blindly.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    fake.fail_after_apply = True
    fake.external_edit_on_readback = True
    try:
        apply_nft_guard(
            zone,
            confirmed=True,
            nft_bin=DEFAULT_NFT_BIN,
            rules_file=root / "rules" / "ru-guard.nft",
            hook_file=root / "hook" / "ru-guard",
            backup_dir=root / "backups",
            state_dir=root / "state",
            runner=fake,
        )
    except NftGuardError as exc:
        assert "rollback was incomplete" in str(exc)
        assert "newer external state" in str(exc)
    else:
        raise AssertionError("external nftables edit was overwritten")

_saved_language = nft_guard_cli.os.environ.get("SD_LANGUAGE")
try:
    nft_guard_cli.os.environ["SD_LANGUAGE"] = "ru"
    assert nft_guard_cli._operator_text("Apply", "Применить") == "Применить"
    nft_guard_cli.os.environ["SD_LANGUAGE"] = "en"
    assert nft_guard_cli._operator_text("Apply", "Применить") == "Apply"
finally:
    if _saved_language is None:
        nft_guard_cli.os.environ.pop("SD_LANGUAGE", None)
    else:
        nft_guard_cli.os.environ["SD_LANGUAGE"] = _saved_language

# Verify direct CLI help in Russian, including a regional locale, and English.
for locale, expected, forbidden in (
    ("ru", "Управление транзакционной защитой nftables RU Guard", "Manage the transactional host-wide"),
    ("ru_RU", "Управление транзакционной защитой nftables RU Guard", "Manage the transactional host-wide"),
    ("en", "Manage the transactional host-wide nftables RU Guard", "Управление транзакционной защитой"),
):
    env = nft_guard_cli.os.environ.copy()
    env["SD_LANGUAGE"] = locale
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "nft_guard.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

nft_guard_cli.os.environ["SD_LANGUAGE"] = "ru_RU"
assert nft_guard_cli._operator_text("Apply", "Применить") == "Применить"

print("Transactional nftables RU Guard tests passed.")
