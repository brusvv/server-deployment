#!/usr/bin/env python3
"""ru6.zone preparation: validation, atomic promotion and preservation."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import source_auto_update as su  # noqa: E402

VALID = "".join(f"2001:db8:{i:x}::/48\n" for i in range(1, 1101)).encode()
NEWER = "".join(f"2001:db8:{i:x}::/48\n" for i in range(2, 1102)).encode()
OLD = b"2001:db8::/32\n"
commands: list[list[str]] = []


def curl(payload, returncode=0):
    def run(command, **kwargs):
        commands.append(command)
        assert Path(command[0]).name == "curl", f"unexpected process: {command}"
        if returncode:
            raise subprocess.CalledProcessError(returncode, command)
        Path(command[-1]).write_bytes(payload)
        return subprocess.CompletedProcess(command, 0, "", "")
    return run


class Sandbox:
    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.target = base / "etc" / "ru6.zone"
        state = base / "state"
        (state / "routing").mkdir(parents=True, mode=0o700)
        lock_paths = (state / "routing" / "locks" / ".ru6-zone.lock",)
        lock_paths[0].parent.mkdir(mode=0o700)
        self.patches = [
            patch.object(su, "IPV6_ZONE", self.target),
            patch.object(su, "STATE", state),
            patch.object(su, "LOCK", state / "routing" / "auto-update.lock"),
            patch.object(su, "BACKUPS", state / "routing" / "backups" / "source-auto-update"),
            patch.object(su, "RESULT", state / "routing" / "result.json"),
            patch.object(su, "_managed_resource_lock_paths", lambda: lock_paths),
        ]
        for item in self.patches:
            item.start()
        self.state = state
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def seed(self, data=OLD, mode=0o644):
        self.target.parent.mkdir(mode=0o755, exist_ok=True)
        self.target.write_bytes(data)
        self.target.chmod(mode)

    def backups(self):
        return sorted((self.state / "routing" / "backups" / "ru-zone").glob("ru6.zone.*.bak"))


def prepare(payload=VALID, returncode=0):
    with patch.object(su.subprocess, "run", curl(payload, returncode)):
        return su.prepare_ipv6_zone()


def rejected(box, **kwargs):
    before = box.target.read_bytes() if box.target.exists() else None
    try:
        prepare(**kwargs)
    except Exception as exc:  # noqa: BLE001
        after = box.target.read_bytes() if box.target.exists() else None
        assert after == before, "previous target was not preserved"
        return exc
    raise AssertionError("preparation must fail")


with Sandbox() as box:
    commands.clear()
    result = prepare()
    assert box.target.read_bytes() == VALID and result["changed"] is True
    info = box.target.stat()
    assert stat.S_IMODE(info.st_mode) == 0o644 and info.st_uid == os.geteuid()
    assert result["records"] == 1100 and result["firewall_changed"] is False
    assert result["ipv6_firewall_enforced"] is False
    assert len(commands) == 1, "only curl may run; no nft or systemd side effects"
    assert not box.backups() and not list(box.target.parent.glob(".ru6*"))
    assert prepare()["changed"] is False and not box.backups()
    assert prepare(NEWER)["changed"] is True and box.target.read_bytes() == NEWER
    assert [p.read_bytes() for p in box.backups()] == [VALID]
    assert stat.S_IMODE(box.backups()[0].stat().st_mode) == 0o600

with Sandbox() as box:
    box.seed()
    for payload in (
        b"", VALID + b"not-a-cidr\n", VALID + b"198.51.100.0/24\n",
        b"2001:db8:1::/48\n", b"2001:db8:1::/48\n" * 1100, b"\xff\xfe\n",
    ):
        rejected(box, payload=payload)
    with patch.object(su, "MAX_ZONE_BYTES", 100), patch("routing.server_guard._MAX_ZONE_BYTES", 100):
        rejected(box)
    rejected(box, returncode=22)
    with patch.object(su.durable_fs, "replace_bytes", side_effect=OSError("disk full")):
        # Restore also uses replace_bytes, so this is reported as recovery-required.
        assert isinstance(rejected(box), su.UpdateRecoveryRequired)

with Sandbox() as box:
    box.seed()
    real_replace, calls = su.durable_fs.replace_bytes, []

    def corrupting(path, data, **kwargs):
        calls.append(path)
        real_replace(path, b"corrupt\n" if len(calls) == 1 else data, **kwargs)

    with patch.object(su.durable_fs, "replace_bytes", corrupting):
        assert "restored" in str(rejected(box))
    assert len(calls) == 2 and box.target.read_bytes() == OLD

with Sandbox() as box:
    real_replace = su.durable_fs.replace_bytes
    with patch.object(su.durable_fs, "replace_bytes",
                      lambda path, data, **kw: real_replace(path, b"corrupt\n", **kw)):
        rejected(box)
    assert not box.target.exists()

with Sandbox() as box:
    box.seed(mode=0o666)
    assert "foreign-owned" in str(rejected(box))
    box.target.unlink()
    outside = box.target.parent / "outside"
    outside.write_bytes(OLD)
    box.target.symlink_to(outside)
    assert "symlink" in str(rejected(box))
    assert outside.read_bytes() == OLD

with Sandbox() as box:
    box.seed()
    unfinished = su.BACKUPS / "20260101T000000Z"
    unfinished.mkdir(parents=True)
    (unfinished / "backup-index.json").write_text("{}")
    commands.clear()
    with patch.object(su, "_read_promotion_index", return_value={"schema_version": 5, "phase": "APPLYING"}):
        assert isinstance(rejected(box), su.UpdateRecoveryRequired)
    assert commands == []

# The installer action never overwrites the updater's persisted result.
with Sandbox() as box:
    with patch.object(sys, "argv", ["x", "prepare-ipv6-zone"]), patch.object(su.subprocess, "run", curl(b"", 22)):
        assert su.main() == 1
    assert not su.RESULT.exists()

print("ipv6 zone preparation tests passed.")
