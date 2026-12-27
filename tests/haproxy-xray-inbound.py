#!/usr/bin/env python3
"""Regression tests for managed Remnawave loopback Xray inbound lifecycle."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "lib" / "routing" / "haproxy_xray_inbound.py"
spec = importlib.util.spec_from_file_location("haproxy_xray_inbound", MODULE_PATH)
manager = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(manager)

PROFILE_UUID = "11111111-1111-4111-8111-111111111111"
PROFILE_NAME = "Disposable VM"


def base_config() -> dict:
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{
            "tag": "Steal",
            "port": 443,
            "protocol": "vless",
            "settings": {"clients": [], "decryption": "none"},
            "streamSettings": {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "show": False,
                    "dest": "/dev/shm/nginx.sock",
                    "xver": 1,
                    "serverNames": ["storage.example.test"],
                    "privateKey": "fixture-private-key-not-real",
                    "shortIds": ["0123456789abcdef"],
                },
            },
            "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
        }],
        "outbounds": [
            {"tag": "DIRECT", "protocol": "freedom"},
            {"tag": "BLOCK", "protocol": "blackhole"},
        ],
        "routing": {"domainStrategy": "IPIfNonMatch", "rules": []},
    }


class FakePanel:
    def __init__(self, config: dict):
        self.profile = {"uuid": PROFILE_UUID, "name": PROFILE_NAME, "config": copy.deepcopy(config)}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.raise_after_patch_commit = False

    def __call__(self, _panel: dict, method: str, path: str, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if method == "GET" and path == manager.PROFILE_LIST_PATH:
            return {"configProfiles": [{"uuid": PROFILE_UUID, "name": PROFILE_NAME}]}
        if method == "GET" and path == manager.PROFILE_BY_UUID_PATH + PROFILE_UUID:
            return copy.deepcopy(self.profile)
        if method == "PATCH" and path == manager.PROFILE_PATCH_PATH:
            assert body["uuid"] == PROFILE_UUID
            self.profile["config"] = copy.deepcopy(body["config"])
            if self.raise_after_patch_commit:
                self.raise_after_patch_commit = False
                raise OSError("simulated connection loss after Panel commit")
            return {"response": {"isUpdated": True}}
        raise AssertionError((method, path, body))


def fake_xray(_config: dict) -> None:
    return None


def expect_error(message: str, fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except manager.InboundError as exc:
        assert message in str(exc), (message, str(exc))
    else:
        raise AssertionError(f"expected InboundError containing {message!r}")


def check_persistence_failures(panel: dict, original: dict) -> None:
    """A state or backup write that fails must not mislead about the PATCH."""
    real_replace = manager.durable_fs.replace_bytes
    real_create = manager.durable_fs.create_bytes

    def fresh(temp: str):
        fake = FakePanel(original)
        plan = manager.prepare(
            panel, profile_uuid=PROFILE_UUID, profile_name=PROFILE_NAME,
            api_call_fn=fake, xray_validator=fake_xray,
        )
        paths = {"state_file": Path(temp) / "state" / "s.json", "backup_dir": Path(temp) / "backups"}
        return fake, plan, paths

    def fail_on_status(status: str):
        def replace(path, data, **kwargs):
            real_replace(path, data, **kwargs)  # visible, then the directory sync fails
            if json.loads(data)["status"] == status:
                raise OSError("disk")
        return replace

    def patched(fake: FakePanel) -> bool:
        return any(call[0] == "PATCH" for call in fake.calls)

    try:
        with tempfile.TemporaryDirectory() as temp:
            fake, plan, paths = fresh(temp)
            manager.durable_fs.replace_bytes = fail_on_status("PENDING")
            expect_error("PATCH", manager.apply, panel, plan, api_call_fn=fake, **paths)
            assert not patched(fake)
            assert manager.read_state(paths["state_file"]) is None, "no PATCH, so no PENDING"

        with tempfile.TemporaryDirectory() as temp:
            fake, plan, paths = fresh(temp)
            manager.durable_fs.replace_bytes = real_replace
            manager.apply(panel, plan, api_call_fn=fake, **paths)
            recorded = paths["state_file"].read_bytes()
            fake.calls.clear()
            manager.durable_fs.replace_bytes = fail_on_status("PENDING")
            expect_error("PATCH", manager.remove, panel, api_call_fn=fake,
                         xray_validator=fake_xray, **paths)
            assert not patched(fake)
            assert paths["state_file"].read_bytes() == recorded, "ACTIVE record must survive"

        with tempfile.TemporaryDirectory() as temp:
            fake, plan, paths = fresh(temp)
            manager.durable_fs.replace_bytes = fail_on_status("ACTIVE")
            expect_error(str(paths["backup_dir"]), manager.apply, panel, plan,
                         api_call_fn=fake, **paths)
            assert patched(fake) and fake.profile["config"] == plan["after_config"]

        with tempfile.TemporaryDirectory() as temp:
            fake, plan, paths = fresh(temp)
            manager.durable_fs.replace_bytes = real_replace

            def refuse(*_args, **_kwargs):
                raise OSError("disk")

            manager.durable_fs.create_bytes = refuse
            expect_error("PATCH", manager.apply, panel, plan, api_call_fn=fake, **paths)
            assert not patched(fake)
            assert manager.read_state(paths["state_file"]) is None
    finally:
        manager.durable_fs.replace_bytes = real_replace
        manager.durable_fs.create_bytes = real_create


def main() -> None:
    original = base_config()
    before, candidate, changed = manager.build_candidate(original)
    assert changed is True
    assert before == original
    assert candidate["inbounds"][0] == original["inbounds"][0]
    assert len(candidate["inbounds"]) == 2
    target = candidate["inbounds"][1]
    assert target["tag"] == "Steal-Haproxy"
    assert target["listen"] == "127.0.0.1"
    assert target["port"] == 1443
    assert target["protocol"] == "vless"
    assert target["settings"] == original["inbounds"][0]["settings"]
    assert target["streamSettings"]["sockopt"]["acceptProxyProtocol"] is True
    assert target["streamSettings"]["realitySettings"] == original["inbounds"][0]["streamSettings"]["realitySettings"]
    assert target["sniffing"] == original["inbounds"][0]["sniffing"]
    assert candidate["outbounds"] == original["outbounds"]
    assert candidate["routing"] == original["routing"]

    # Candidate construction is idempotent, but an untracked existing inbound
    # cannot be silently adopted by the lifecycle manager.
    _, same_candidate, changed_again = manager.build_candidate(candidate)
    assert changed_again is False and same_candidate == candidate
    panel = {"url": "https://panel.invalid", "token": "mock-token"}
    already_present_panel = FakePanel(candidate)
    existing_validation = []
    existing_plan = manager.prepare(
        panel, profile_uuid=PROFILE_UUID, profile_name=PROFILE_NAME,
        api_call_fn=already_present_panel,
        xray_validator=lambda config: existing_validation.append(copy.deepcopy(config)),
    )
    assert existing_plan["changed"] is False
    assert existing_validation == [candidate], "existing inbound must still receive a full Xray config test"
    fake = FakePanel(original)
    plan = manager.prepare(
        panel, profile_uuid=PROFILE_UUID, profile_name=PROFILE_NAME,
        api_call_fn=fake, xray_validator=fake_xray,
    )
    assert plan["changed"] is True
    assert plan["after_config"] == candidate
    expect_error(
        "not tracked",
        manager.apply,
        panel,
        {**plan, "changed": False},
    )

    # Fail closed on wrong source shape, public acceptProxyProtocol, duplicate tags,
    # and port collisions.
    invalid_cases = [
        (
            {**copy.deepcopy(original), "inbounds": [{**original["inbounds"][0], "port": 8443}]},
            "должен использовать публичный порт 443",
        ),
        (
            {**copy.deepcopy(original), "inbounds": [{
                **original["inbounds"][0],
                "streamSettings": {
                    **original["inbounds"][0]["streamSettings"],
                    "sockopt": {"acceptProxyProtocol": True},
                },
            }]},
            "уже принимает PROXY protocol",
        ),
        (
            {**copy.deepcopy(original), "inbounds": original["inbounds"] * 2},
            "найден 2 раз",
        ),
        (
            {**copy.deepcopy(original), "inbounds": original["inbounds"] + [{"tag": "Other", "port": 1443}]},
            "уже используется inbound",
        ),
    ]
    for invalid, message in invalid_cases:
        expect_error(message, manager.build_candidate, invalid)
    expect_error("должен прослушивать только 127.0.0.1", manager.build_candidate, original, loopback_host="0.0.0.0")

    with tempfile.TemporaryDirectory(prefix="haproxy-xray-inbound-") as temp:
        root = Path(temp)
        state_file = root / "state" / "haproxy-xray-inbound.json"
        backup_dir = root / "backups"
        fake = FakePanel(original)
        fake.raise_after_patch_commit = True
        result = manager.apply(
            panel, plan, state_file=state_file, backup_dir=backup_dir,
            api_call_fn=fake,
        )
        assert result["applied"] is True and result["status"] == "ACTIVE"
        assert len(list(backup_dir.glob("*.json"))) == 1, "apply should create exactly one backup"
        assert stat.S_IMODE(backup_dir.stat().st_mode) == 0o700
        backup_file = next(backup_dir.glob("*.json"))
        assert stat.S_IMODE(backup_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
        assert fake.profile["config"] == candidate
        assert manager.inspect_status(panel, state_file, fake)["state"] == "ACTIVE"
        state = manager.read_state(state_file)
        assert state["status"] == "ACTIVE"
        assert state["inbound_sha256"] == manager.sha256_json(candidate["inbounds"][1])
        saved_backup = json.loads(backup_file.read_text(encoding="utf-8"))
        assert saved_backup["config"] == original
        assert saved_backup["kind"] == "server-deployment-haproxy-xray-inbound"

        # Remove only the tracked, unchanged managed inbound; preserve any later
        # unrelated profile setting and verify a full-config candidate before PATCH.
        fake.profile["config"]["log"]["loglevel"] = "info"
        removed = manager.remove(
            panel, state_file=state_file, backup_dir=backup_dir,
            api_call_fn=fake, xray_validator=fake_xray,
        )
        assert removed["removed"] is True
        expected_after_remove = copy.deepcopy(original)
        expected_after_remove["log"]["loglevel"] = "info"
        assert fake.profile["config"] == expected_after_remove
        assert manager.inspect_status(panel, state_file, fake)["state"] == "OFF"
        assert len(list(backup_dir.glob("*.json"))) == 2

        # A target that reappears after removal is drift, not silently OFF.
        fake.profile["config"] = copy.deepcopy(candidate)
        assert manager.inspect_status(panel, state_file, fake)["state"] == "DRIFTED"

    # Optimistic concurrency: never PATCH over a profile changed after preview.
    fake = FakePanel(original)
    concurrent_plan = manager.prepare(
        panel, profile_uuid=PROFILE_UUID, profile_name=PROFILE_NAME,
        api_call_fn=fake, xray_validator=fake_xray,
    )
    fake.profile["config"]["log"]["loglevel"] = "debug"
    with tempfile.TemporaryDirectory(prefix="haproxy-xray-concurrency-") as temp:
        state_file = Path(temp) / "state.json"
        expect_error(
            "Устаревший PATCH не отправлялся",
            manager.apply,
            panel,
            concurrent_plan,
            state_file=state_file,
            backup_dir=Path(temp) / "backups",
            api_call_fn=fake,
        )
        assert fake.profile["config"]["log"]["loglevel"] == "debug"
        assert not any(call[0] == "PATCH" for call in fake.calls)
        assert manager.read_state(state_file) is None

    check_persistence_failures(panel, original)

    # The command-line helper uses the shared operator language and real ANSI escapes.
    original_language = manager.os.environ.get("SD_LANGUAGE")
    original_no_color = manager.os.environ.get("NO_COLOR")
    original_term = manager.os.environ.get("TERM")
    original_force_color = manager.os.environ.get("SD_FORCE_COLOR")
    try:
        manager.os.environ["SD_LANGUAGE"] = "ru"
        assert manager._operator_text("Status", "Состояние") == "Состояние"
        manager.os.environ["SD_LANGUAGE"] = "ru_RU"
        assert manager._operator_text("Status", "Состояние") == "Состояние"
        manager.os.environ["SD_LANGUAGE"] = "en"
        assert manager._operator_text("Status", "Состояние") == "Status"
        manager.os.environ.pop("NO_COLOR", None)
        manager.os.environ["TERM"] = "xterm-256color"
        manager.os.environ.pop("SD_FORCE_COLOR", None)
        class Tty:
            def isatty(self):
                return True
        assert manager._paint("heading", "heading", stream=Tty()) == "\x1b[1;36mheading\x1b[0m"
        manager.os.environ["NO_COLOR"] = "1"
        assert manager._paint("heading", "heading", stream=Tty()) == "heading"
    finally:
        for key, value in (("SD_LANGUAGE", original_language), ("NO_COLOR", original_no_color),
                           ("TERM", original_term), ("SD_FORCE_COLOR", original_force_color)):
            if value is None:
                manager.os.environ.pop(key, None)
            else:
                manager.os.environ[key] = value

    # The Xray validator must pass the whole profile via stdin and use -test.
    captured = {}

    class ProcessResult:
        returncode = 0
        stdout = ""
        stderr = ""

    def runner(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return ProcessResult()

    manager.validate_xray_config(candidate, container="remnanode-test", runner=runner)
    assert captured["command"] == [
        "docker", "exec", "-i", "remnanode-test", "/usr/local/bin/xray",
        "run", "-test", "-config=stdin:",
    ]
    assert json.loads(captured["kwargs"]["input"]) == candidate
    assert captured["kwargs"]["timeout"] == 60

    print("HAProxy Xray loopback inbound lifecycle tests passed.")


if __name__ == "__main__":
    main()
