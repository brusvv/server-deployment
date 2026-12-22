#!/usr/bin/env python3
"""Fixture/fault-injection tests for transactional nftables RU Guard."""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import os
from pathlib import Path
import stat
import subprocess
import shutil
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
    ZoneSnapshot,
    apply_nft_guard,
    _preflight_nft_namespace,
    apply_nft_guard_disable,
    build_nft_plan,
    inspect_nft_state,
    preview_nft_guard,
    preview_nft_guard_disable,
    preview_nft_guard_restore,
    restore_nft_guard_backup,
    status_nft_guard,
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

_disable_cancel_stdout = _InteractiveBuffer()
_disable_cancel_stderr = io.StringIO()
with patch.dict(nft_guard_cli.os.environ, {"SD_LANGUAGE": "en"}), patch("sys.stdin", _InteractiveBuffer()), patch("sys.stdout", _disable_cancel_stdout), patch("sys.stderr", _disable_cancel_stderr), patch("builtins.input", side_effect=KeyboardInterrupt), patch("os.geteuid", return_value=0):
    disable_cancel_code = nft_guard_cli.main(["disable"])
assert disable_cancel_code == 130
assert "Cancelled before confirmation; no changes were applied." in _disable_cancel_stderr.getvalue()
assert "Traceback" not in _disable_cancel_stderr.getvalue()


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
        self.table_handle: int | None = None
        self.next_table_handle = 100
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

        if args == ["-j", "-a", "list", "tables"]:
            tables = []
            if self.table_text is not None:
                if self.table_handle is None:
                    self.table_handle = self.next_table_handle
                    self.next_table_handle += 1
                tables.append({"table": {"family": TABLE_FAMILY, "name": TABLE_NAME, "handle": self.table_handle}})
            tables.append({"table": {"family": "inet", "name": "operator-table", "handle": 7}})
            return self._result(json.dumps({"nftables": tables}))

        if args == ["-j", "list", "tables"]:
            tables = []
            if self.table_text is not None:
                tables.append({"table": {"family": TABLE_FAMILY, "name": TABLE_NAME}})
            tables.append({"table": {"family": "inet", "name": "operator-table"}})
            return self._result(json.dumps({"nftables": tables}))

        if args == ["-s", "-y", "list", "table", TABLE_FAMILY, TABLE_NAME]:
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

        if args == ["-s", "list", "table", TABLE_FAMILY, TABLE_NAME]:
            if self.table_text is None:
                return self._result(stderr="No such file or directory", code=1)
            return self._result(self.table_text.replace("priority 0", "priority filter"))

        if len(args) == 5 and args[:4] == ["delete", "table", TABLE_FAMILY, "handle"]:
            requested_handle = int(args[4])
            if self.table_text is None or self.table_handle != requested_handle:
                return self._result(stderr="No such table handle", code=1)
            if self.fail_restore and self.apply_count:
                return self._result(stderr="simulated external restore conflict", code=1)
            self.table_text = None
            self.table_handle = None
            return self._result()

        if args == ["delete", "table", TABLE_FAMILY, TABLE_NAME]:
            if self.fail_restore and self.apply_count:
                return self._result(stderr="simulated external restore conflict", code=1)
            self.table_text = None
            self.table_handle = None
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
                self.table_handle = None
                batch = batch[len("delete table inet rw-guard\n"):]
            if batch.lstrip().startswith("table inet rw-guard"):
                if self.table_text is None:
                    self.table_handle = self.next_table_handle
                    self.next_table_handle += 1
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


# MTProxyL-inspired kernel preflight: test the candidate table in a
# disposable network namespace before touching the host ruleset.
class FakeNamespaceRunner:
    def __init__(self, *, probe_code=0, apply_code=0):
        self.probe_code = probe_code
        self.apply_code = apply_code
        self.commands = []
        self.candidate = None

    def __call__(self, command, **kwargs):
        self.commands.append(list(command))
        if command == ["/usr/bin/unshare", "--net", "--", "true"]:
            return SimpleNamespace(stdout="", stderr="namespace unavailable", returncode=self.probe_code)
        if command[:4] == ["/usr/bin/unshare", "--net", "--", DEFAULT_NFT_BIN]:
            self.candidate = Path(command[-1]).read_text(encoding="utf-8")
            return SimpleNamespace(
                stdout="",
                stderr="simulated kernel rejection" if self.apply_code else "",
                returncode=self.apply_code,
            )
        return SimpleNamespace(stdout="", stderr="unexpected command", returncode=1)


candidate_table = render_nft_table(
    ZoneSnapshot(
        path="isolated-preflight-fixture",
        sha256="a" * 64,
        raw_record_count=1,
        unique_network_count=1,
        networks=(ipaddress.ip_network("198.51.100.0/24"),),
    )
)
namespace_runner = FakeNamespaceRunner()
namespace_result = _preflight_nft_namespace(
    candidate_table,
    nft_bin=DEFAULT_NFT_BIN,
    runner=namespace_runner,
    unshare_bin="/usr/bin/unshare",
)
assert namespace_result["status"] == "PASS"
assert namespace_result["method"] == "isolated_network_namespace"
assert namespace_runner.candidate == candidate_table
assert len(namespace_runner.commands) == 2
assert not Path(namespace_runner.commands[-1][-1]).exists()

unavailable_runner = FakeNamespaceRunner(probe_code=1)
unavailable_result = _preflight_nft_namespace(
    candidate_table,
    nft_bin=DEFAULT_NFT_BIN,
    runner=unavailable_runner,
    unshare_bin="/usr/bin/unshare",
)
assert unavailable_result["status"] == "SKIPPED"
assert len(unavailable_runner.commands) == 1

rejecting_runner = FakeNamespaceRunner(apply_code=1)
raises(
    NftGuardError,
    _preflight_nft_namespace,
    candidate_table,
    nft_bin=DEFAULT_NFT_BIN,
    runner=rejecting_runner,
    unshare_bin="/usr/bin/unshare",
)
assert not Path(rejecting_runner.commands[-1][-1]).exists()

# When the CI/host environment permits network namespaces and has nft installed,
# exercise the real kernel path as well. Restricted runners report an explicit
# skip rather than weakening the mandatory nft -c check used by live apply.
real_nft = shutil.which("nft")
if real_nft and shutil.which("unshare"):
    real_preflight = _preflight_nft_namespace(
        candidate_table,
        nft_bin=real_nft,
        runner=subprocess.run,
    )
    assert real_preflight["status"] in {"PASS", "SKIPPED"}
    print(f"nftables isolated-kernel preflight: {real_preflight['status']}")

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


# Disable is transactional: it removes only the owned table and recognized
# persistence files, backs up the previous state, and preserves other tables.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    applied = apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    assert applied["applied"] is True
    status = status_nft_guard(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert status["status"] == "ACTIVE"
    preview = preview_nft_guard_disable(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert preview["changed"] is True
    assert preview["other_nftables_tables"] == "preserved"
    disabled = apply_nft_guard_disable(
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    assert disabled["disabled"] is True
    assert fake.table_text is None
    assert not rules.exists() and not hook.exists()
    assert status_nft_guard(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )["status"] == "OFF"
    backup = Path(disabled["backup"])
    assert backup.is_file() and stat.S_IMODE(backup.stat().st_mode) == 0o600
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert saved["kind"] == "server-deployment-nft-ru-guard-disable"
    assert saved["table_existed"] is True
    assert saved["rules_file_existed"] is True and saved["hook_file_existed"] is True

    # A modified backup containing an extra top-level nft command is rejected.
    malicious = dict(saved)
    original_table = base64.b64decode(saved["table_text_base64"])
    malicious["table_text_base64"] = base64.b64encode(b"flush ruleset\\n" + original_table).decode("ascii")
    malicious_backup = backups / "nft-ru-guard-disable-malicious.json"
    malicious_backup.write_text(json.dumps(malicious), encoding="utf-8")
    malicious_backup.chmod(0o600)
    raises(
        NftGuardError, preview_nft_guard_restore, malicious_backup,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    # Persistence payloads are validated too: a forged backup must not be
    # able to restore extra nft commands or arbitrary shell hook commands.
    malicious_rules = dict(saved)
    malicious_rules["rules_file_base64"] = base64.b64encode(
        b"flush ruleset\\n" + base64.b64decode(saved["rules_file_base64"])
    ).decode("ascii")
    malicious_rules_backup = backups / "nft-ru-guard-disable-malicious-rules.json"
    malicious_rules_backup.write_text(json.dumps(malicious_rules), encoding="utf-8")
    malicious_rules_backup.chmod(0o600)
    raises(
        NftGuardError, preview_nft_guard_restore, malicious_rules_backup,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    malicious_hook = dict(saved)
    malicious_hook["hook_file_base64"] = base64.b64encode(
        base64.b64decode(saved["hook_file_base64"]) + b"\\n# injected\\nflush ruleset\\n"
    ).decode("ascii")
    malicious_hook_backup = backups / "nft-ru-guard-disable-malicious-hook.json"
    malicious_hook_backup.write_text(json.dumps(malicious_hook), encoding="utf-8")
    malicious_hook_backup.chmod(0o600)
    raises(
        NftGuardError, preview_nft_guard_restore, malicious_hook_backup,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert apply_nft_guard_disable(
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )["reason"] == "already_disabled"

    restore_preview = preview_nft_guard_restore(
        backup, nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert restore_preview["can_restore_without_overwriting_external_state"] is True
    restored = restore_nft_guard_backup(
        backup, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    assert restored["restored"] is True
    assert fake.table_text is not None and OWNER_PREFIX in fake.table_text
    assert rules.read_bytes() == base64.b64decode(saved["rules_file_base64"])
    assert hook.read_bytes() == base64.b64decode(saved["hook_file_base64"])
    assert status_nft_guard(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )["status"] == "ACTIVE"

    # A foreign table created after backup must never be overwritten.
    foreign_table = 'table inet rw-guard { comment "external-owner"; }\\n'
    fake.table_text = foreign_table
    conflict = preview_nft_guard_restore(
        backup, nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert conflict["can_restore_without_overwriting_external_state"] is False
    raises(
        NftGuardError, restore_nft_guard_backup, backup,
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )



# A partial restore failure compensates only the table/files introduced by
# this restore and returns the host to its exact pre-restore state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    disabled = apply_nft_guard_disable(
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    recovery_backup = Path(disabled["backup"])
    before = inspect_nft_state(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    original_write = nft_guard_cli._write_atomic
    writes = 0

    def fail_second_restore_write(*args, **kwargs):
        global writes
        writes += 1
        if writes == 2:
            raise NftGuardError("simulated second restore file write failure")
        return original_write(*args, **kwargs)

    try:
        with patch("routing.nft_guard._write_atomic", side_effect=fail_second_restore_write):
            restore_nft_guard_backup(
                recovery_backup, confirmed=True, nft_bin=DEFAULT_NFT_BIN,
                rules_file=rules, hook_file=hook, backup_dir=backups,
                state_dir=root / "state", runner=fake,
            )
    except NftGuardError as exc:
        assert "pre-recovery state was restored" in str(exc)
    else:
        raise AssertionError("partial recovery unexpectedly succeeded")
    assert inspect_nft_state(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    ) == before
    assert fake.table_text is None and not rules.exists() and not hook.exists()


# A failure after the live table and first persistence file are removed restores
# the exact prior table, rules file and hook rather than leaving a partial disable.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
    )
    before_table = fake.table_text
    before_rules = rules.read_bytes()
    before_hook = hook.read_bytes()
    original_remove = nft_guard_cli._remove_managed_file
    remove_calls = 0

    def fail_second_remove(*args, **kwargs):
        nonlocal_placeholder = None
        global remove_calls
        remove_calls += 1
        if remove_calls == 2:
            raise NftGuardError("simulated persistence removal failure")
        return original_remove(*args, **kwargs)

    try:
        with patch("routing.nft_guard._remove_managed_file", side_effect=fail_second_remove):
            apply_nft_guard_disable(
                confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
                hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
            )
    except NftGuardError as exc:
        assert "previous state was restored" in str(exc)
    else:
        raise AssertionError("partial nftables disable unexpectedly succeeded")
    assert fake.table_text == before_table
    assert rules.read_bytes() == before_rules and hook.read_bytes() == before_hook
    assert status_nft_guard(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )["status"] == "ACTIVE"


# Residual persistence files without the live table require recovery review,
# not a misleading OFF state or an unsafe enable/disable action.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fake = FakeNft()
    rules = root / "rules" / "ru-guard.nft"
    hook = root / "hook" / "ru-guard"
    rules.parent.mkdir(parents=True)
    hook.parent.mkdir(parents=True)
    rules.write_text("table inet rw-guard { comment \"server-deployment:ru-guard:v1\"; }\\n", encoding="utf-8")
    hook.write_text("#!/bin/sh\\n# ru-guard.nft persistence hook\\n", encoding="utf-8")
    assert status_nft_guard(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )["status"] == "RECOVERY_REQUIRED"



# A same-named foreign table substituted after the disable backup is created
# must be detected by the immediate pre-delete read-back; nft delete is never run.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
    )
    foreign = (
        "table inet rw-guard {\\n"
        '  comment "external-owner replacement after backup"\\n'
        "  chain input { type filter hook input priority 0; policy accept; }\\n"
        "}\\n"
    )
    original_backup = nft_guard_cli._backup_disable_state

    def replace_table_after_backup(directory, state):
        result = original_backup(directory, state)
        fake.table_text = foreign
        fake.table_handle = (fake.table_handle or 100) + 1
        return result

    try:
        with patch("routing.nft_guard._backup_disable_state", side_effect=replace_table_after_backup):
            apply_nft_guard_disable(
                confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
                hook_file=hook, backup_dir=root / "backups",
                state_dir=root / "state", runner=fake,
            )
    except NftGuardError as exc:
        assert "changed after disable backup" in str(exc)
    else:
        raise AssertionError("disable deleted a foreign same-named table substituted after backup")
    assert fake.table_text == foreign
    assert not any(
        command[1:] == ["delete", "table", TABLE_FAMILY, TABLE_NAME]
        or (len(command) >= 5 and command[1:4] == ["delete", "table", TABLE_FAMILY])
        for command in fake.commands
    )



# A replacement between the final inspection and delete is protected by the
# kernel table handle: delete-by-old-handle cannot delete the replacement.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups", state_dir=root / "state", runner=fake,
    )
    old_handle = fake.table_handle
    assert isinstance(old_handle, int) and old_handle > 0
    replacement_handle = old_handle + 1000
    foreign = (
        "table inet rw-guard {\\n"
        '  comment "external-owner replaced table after final inspection"\\n'
        "  chain input { type filter hook input priority 0; policy accept; }\\n"
        "}\\n"
    )
    attempted = []

    def replace_at_delete(command, **kwargs):
        if command[1:] == ["delete", "table", TABLE_FAMILY, "handle", str(old_handle)]:
            fake.table_text = foreign
            fake.table_handle = replacement_handle
            attempted.append(list(command))
        return fake(command, **kwargs)

    try:
        apply_nft_guard_disable(
            confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
            hook_file=hook, backup_dir=root / "backups", state_dir=root / "state",
            runner=replace_at_delete,
        )
    except NftGuardError as exc:
        assert "rollback was incomplete" in str(exc)
    else:
        raise AssertionError("disable unexpectedly succeeded after table replacement at delete")
    assert attempted == [[DEFAULT_NFT_BIN, "delete", "table", TABLE_FAMILY, "handle", str(old_handle)]]
    assert fake.table_text == foreign
    assert fake.table_handle == replacement_handle

# Legacy RU Guard ownership recognition does not imply a safe Disable -> Restore
# contract. An unmarked legacy table/rules/hook is refused before backup creation.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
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
    old_hook = b"#!/bin/sh\n# ru-guard.nft historical hook; exact source unavailable\nnft list table inet rw-guard >/dev/null\n"
    rules.write_text(old_table, encoding="utf-8")
    hook.write_bytes(old_hook)
    before_table = fake.table_text
    before_rules = rules.read_bytes()
    before_hook = hook.read_bytes()
    backups = root / "backups"

    try:
        apply_nft_guard_disable(
            confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
            hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
        )
    except NftGuardError as exc:
        assert "legacy RU Guard table" in str(exc)
    else:
        raise AssertionError("Disable accepted legacy state that strict Restore cannot validate")

    assert fake.table_text == before_table
    assert rules.read_bytes() == before_rules
    assert hook.read_bytes() == before_hook
    assert not backups.exists()
    assert not any(
        command[1:] == ["delete", "table", TABLE_FAMILY, TABLE_NAME]
        for command in fake.commands
    )

# Even an owned current-format table must not be disabled with an arbitrary
# persistence hook that Restore will reject later.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "apply-backups",
        state_dir=root / "state", runner=fake,
    )
    rules_before = rules.read_bytes()
    hook.write_bytes(b"#!/bin/sh\n# ru-guard.nft managed hook with an extra command\nnft list table inet rw-guard >/dev/null\ntrue\n")
    hook_before = hook.read_bytes()
    table_before = fake.table_text
    backups = root / "disable-backups"

    try:
        apply_nft_guard_disable(
            confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
            hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
        )
    except NftGuardError as exc:
        assert "exact managed hook template" in str(exc)
    else:
        raise AssertionError("Disable accepted an arbitrary persistence hook")

    assert fake.table_text == table_before
    assert rules.read_bytes() == rules_before
    assert hook.read_bytes() == hook_before
    assert not backups.exists()



# nft defaults priority 0 to the symbolic "filter" name. Read-back for
# recovery comparisons must request numeric priorities with -y.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=root / "backups",
        state_dir=root / "state", runner=fake,
    )
    symbolic = fake(["nft", "-s", "list", "table", TABLE_FAMILY, TABLE_NAME])
    numeric = fake(["nft", "-s", "-y", "list", "table", TABLE_FAMILY, TABLE_NAME])
    assert "priority filter" in symbolic.stdout
    assert "priority 0" in numeric.stdout

    fake.commands.clear()
    observed = inspect_nft_state(
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    assert observed.table_text == rules.read_text(encoding="utf-8")
    assert any(
        command[1:4] == ["-s", "-y", "list"]
        for command in fake.commands
    ), "live table read-back must request numeric chain priorities"
    assert 'CURRENT=$("$NFT" -s -y list table inet rw-guard)' in hook.read_text(encoding="utf-8")



# Create-only restore publication must not replace a path created after preflight.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target_file = root / "restored.rules"
    nft_guard_cli._write_atomic(
        target_file, b"owned restore payload", mode=0o600, replace_existing=False,
    )
    assert target_file.read_bytes() == b"owned restore payload"
    assert stat.S_IMODE(target_file.stat().st_mode) == 0o600
    assert target_file.stat().st_nlink == 1

    raced_file = root / "raced.rules"
    original_link = nft_guard_cli.os.link

    def create_external_before_publish(source, destination, **kwargs):
        Path(destination).write_bytes(b"external file created after restore preview")
        return original_link(source, destination, **kwargs)

    try:
        with patch("routing.nft_guard.os.link", side_effect=create_external_before_publish):
            nft_guard_cli._write_atomic(
                raced_file, b"restore must not overwrite this",
                mode=0o600, replace_existing=False,
            )
    except NftGuardError as exc:
        assert "create-only target appeared" in str(exc)
    else:
        raise AssertionError("create-only recovery publication overwrote a file created after preflight")
    assert raced_file.read_bytes() == b"external file created after restore preview"
    assert not list(root.glob(".raced.rules.*")), "temporary create-only publication file leaked"

# The candidate table and persistence hook stay IPv4-only.
_ipv4_table = render_nft_table(
    ZoneSnapshot(
        path="ipv4-only-fixture",
        sha256="b" * 64,
        raw_record_count=1,
        unique_network_count=1,
        networks=(ipaddress.ip_network("198.51.100.0/24"),),
    )
)
assert "chain input" not in _ipv4_table
assert "hook input" not in _ipv4_table
assert "icmpv6" not in _ipv4_table.lower()
_ipv4_hook = render_ifup_hook()
assert "chain input" not in _ipv4_hook
assert "hook input" not in _ipv4_hook
assert "ip6" not in _ipv4_hook

# Direct CLI help and operator-facing strings honor both base and regional locales.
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

# Recovery snapshots reject symlinks, hardlinks and non-private files before parsing.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    backup = Path(apply_nft_guard_disable(
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )["backup"])
    symlink = root / "backup-symlink.json"
    symlink.symlink_to(backup)
    raises(
        NftGuardError, preview_nft_guard_restore, symlink,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    hardlink = root / "backup-hardlink.json"
    hardlink.hardlink_to(backup)
    raises(
        NftGuardError, preview_nft_guard_restore, hardlink,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )
    loose_copy = root / "backup-loose.json"
    loose_copy.write_bytes(backup.read_bytes())
    loose_copy.chmod(0o644)
    raises(
        NftGuardError, preview_nft_guard_restore, loose_copy,
        nft_bin=DEFAULT_NFT_BIN, rules_file=rules, hook_file=hook, runner=fake,
    )

# If an external actor replaces a restored table before compensating rollback,
# rollback must refuse to delete it by name or by the stale handle.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    write_zone(zone)
    fake = FakeNft()
    rules = root / "etc" / "nftables.d" / "ru-guard.nft"
    hook = root / "etc" / "network" / "if-up.d" / "ru-guard"
    backups = root / "backups"
    apply_nft_guard(
        zone, confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )
    recovery_backup = Path(apply_nft_guard_disable(
        confirmed=True, nft_bin=DEFAULT_NFT_BIN, rules_file=rules,
        hook_file=hook, backup_dir=backups, state_dir=root / "state", runner=fake,
    )["backup"])
    foreign = (
        "table inet rw-guard {\\n"
        '  comment "external-owner replacement during rollback";\\n'
        "  chain input { type filter hook input priority 0; policy accept; }\\n"
        "}\\n"
    )

    def replace_before_rollback(path, content, **kwargs):
        if Path(path) == hook:
            fake.table_text = foreign
            fake.table_handle = (fake.table_handle or 100) + 1000
            raise NftGuardError("simulated persistence restore failure after external table replacement")
        return original_atomic_write(path, content, **kwargs)

    original_atomic_write = nft_guard_cli._write_atomic
    restore_command_start = len(fake.commands)
    try:
        with patch("routing.nft_guard._write_atomic", side_effect=replace_before_rollback):
            restore_nft_guard_backup(
                recovery_backup, confirmed=True, nft_bin=DEFAULT_NFT_BIN,
                rules_file=rules, hook_file=hook, backup_dir=backups,
                state_dir=root / "state", runner=fake,
            )
    except NftGuardError as exc:
        assert "pre-recovery rollback was incomplete" in str(exc)
    else:
        raise AssertionError("restore rollback unexpectedly deleted an externally replaced table")
    assert fake.table_text == foreign
    restore_commands = fake.commands[restore_command_start:]
    assert not any(
        command[1:] == ["delete", "table", TABLE_FAMILY, TABLE_NAME]
        for command in restore_commands
    )
    assert not any(
        len(command) >= 6 and command[1:4] == ["delete", "table", TABLE_FAMILY]
        and command[4] == "handle"
        for command in restore_commands
    )

# A same-path file substitution between snapshot validation and unlink must
# preserve the replacement instead of deleting an external file by name.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = root / "ru-guard.nft"
    target.write_bytes(b"managed rules snapshot")
    target.chmod(0o644)
    replacement = root / "external-replacement"
    replacement.write_bytes(b"external rules file created after snapshot")
    replacement.chmod(0o644)
    original_rename = os.rename

    def substitute_before_quarantine(src, dst, *args, **kwargs):
        if str(src) == target.name and kwargs.get("src_dir_fd") is not None:
            os.replace(replacement, target)
        return original_rename(src, dst, *args, **kwargs)

    try:
        with patch("routing.nft_guard.os.rename", side_effect=substitute_before_quarantine):
            nft_guard_cli._remove_managed_file(
                target, expected=b"managed rules snapshot",
                expected_mode=0o644, label="RU Guard rules file",
            )
    except NftGuardError as exc:
        assert "changed during removal" in str(exc)
    else:
        raise AssertionError("file replacement racing with Disable was deleted")
    assert target.read_bytes() == b"external rules file created after snapshot"
    assert not list(root.glob(".*.server-deployment-remove-*")), "replacement quarantine leaked"

# A hard-linked persistence file is not accepted as a uniquely owned managed object.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = root / "ru-guard.nft"
    target.write_bytes(b"managed rules snapshot")
    target.chmod(0o644)
    other_link = root / "external-reference"
    os.link(target, other_link)
    try:
        nft_guard_cli._remove_managed_file(
            target, expected=b"managed rules snapshot",
            expected_mode=0o644, label="RU Guard rules file",
        )
    except NftGuardError as exc:
        assert "single-linked regular file" in str(exc)
    else:
        raise AssertionError("hard-linked external persistence file was accepted for removal")
    assert target.read_bytes() == b"managed rules snapshot"
    assert other_link.read_bytes() == b"managed rules snapshot"


# Rollback removal delegates to the same descriptor-relative quarantine
# operation; a same-name replacement after the rollback read-back is preserved.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = root / "new-managed.rules"
    target.write_bytes(b"restore-created managed payload")
    target.chmod(0o644)
    replacement = root / "external.rules"
    replacement.write_bytes(b"external replacement during rollback")
    replacement.chmod(0o644)
    original_rename = os.rename

    def substitute_before_rollback_quarantine(src, dst, *args, **kwargs):
        if str(src) == target.name and kwargs.get("src_dir_fd") is not None:
            os.replace(replacement, target)
        return original_rename(src, dst, *args, **kwargs)

    try:
        with patch("routing.nft_guard.os.rename", side_effect=substitute_before_rollback_quarantine):
            nft_guard_cli._restore_file(
                target,
                existed_before=False,
                content=None,
                mode=0o600,
                expected_current=b"restore-created managed payload",
                expected_current_mode=0o644,
            )
    except NftGuardError as exc:
        assert "changed during removal" in str(exc)
    else:
        raise AssertionError("restore rollback removed an external same-name replacement")
    assert target.read_bytes() == b"external replacement during rollback"
    assert not list(root.glob(".*.server-deployment-remove-*")), "rollback quarantine leaked"


# Restoring an existing persistence file must not replace a new same-name
# external file that appears between before-image validation and quarantine.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = root / "ru-guard.nft"
    target.write_bytes(b"restore target content")
    target.chmod(0o644)
    replacement = root / "external-replacement"
    replacement.write_bytes(b"external file must survive")
    replacement.chmod(0o644)
    original_rename = os.rename

    def substitute_before_replace_quarantine(src, dst, *args, **kwargs):
        if str(src) == target.name and kwargs.get("src_dir_fd") is not None:
            os.replace(replacement, target)
        return original_rename(src, dst, *args, **kwargs)

    try:
        with patch("routing.nft_guard.os.rename", side_effect=substitute_before_replace_quarantine):
            nft_guard_cli._replace_managed_file(
                target,
                expected_current=b"restore target content",
                expected_current_mode=0o644,
                content=b"pre-recovery original content",
                mode=0o644,
                label="RU Guard rules file",
            )
    except NftGuardError as exc:
        assert "changed during replacement" in str(exc)
    else:
        raise AssertionError("restore replaced an external same-name file")
    assert target.read_bytes() == b"external file must survive"
    assert not list(root.glob(".*.server-deployment-new-*")), "replacement temporary file leaked"
    assert not list(root.glob(".*.server-deployment-before-*")), "replacement quarantine leaked"


# A writer that replaces the just-published destination before temporary
# cleanup must not cause the previous-state quarantine to be deleted.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = root / "ru-guard.nft"
    target.write_bytes(b"restore target content")
    target.chmod(0o644)
    replacement = root / "external-after-publication"
    replacement.write_bytes(b"external post-publication data")
    replacement.chmod(0o644)
    original_unlink = os.unlink

    def substitute_after_publication(path, *args, **kwargs):
        if str(path).startswith(".ru-guard.nft.server-deployment-new-"):
            os.replace(replacement, target)
        return original_unlink(path, *args, **kwargs)

    try:
        with patch("routing.nft_guard.os.unlink", side_effect=substitute_after_publication):
            nft_guard_cli._replace_managed_file(
                target,
                expected_current=b"restore target content",
                expected_current_mode=0o644,
                content=b"pre-recovery original content",
                mode=0o644,
                label="RU Guard rules file",
            )
    except NftGuardError as exc:
        assert "destination changed after publication" in str(exc)
    else:
        raise AssertionError("restore accepted a replacement after publishing its new file")
    assert target.read_bytes() == b"external post-publication data"
    quarantines = list(root.glob(".*.server-deployment-before-*"))
    assert len(quarantines) == 1 and quarantines[0].read_bytes() == b"restore target content"


print("Transactional nftables RU Guard tests passed.")
