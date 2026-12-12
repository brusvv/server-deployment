#!/usr/bin/env python3
"""Fixture tests for Response Rules, subscription delivery mapping and rollback."""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch as mock_patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "subscription_settings", ROOT / "lib" / "routing" / "subscription_settings.py"
)
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)

UUID = "550e8400-e29b-41d4-a716-446655440000"


class FakePanel:
    def __init__(self):
        self.settings = {
            "uuid": UUID,
            "serveJsonAtBaseSubscription": False,
            "hwidSettings": {
                "enabled": False,
                "fallbackDeviceLimit": 3,
                "maxDevicesAnnounce": None,
                "futureField": "preserve",
            },
            "responseRules": {
                "version": "1",
                "settings": {
                    "disableSubscriptionAccessByPath": True,
                    "futureSettingsField": "preserve",
                },
                "rules": [],
                "futureRulesField": "preserve",
            },
            "unrelatedSettings": {"preserve": True},
        }
        self.calls = []
        self.mutate_on_read = False
        self.read_count = 0
        self.fail_after_commit = False
        self.fail_rollback = False
        self.patch_count = 0

    def __call__(self, panel, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if path != module.SETTINGS_PATH:
            raise AssertionError((method, path))
        if method == "GET":
            self.read_count += 1
            if self.mutate_on_read and self.read_count == 2:
                self.settings["responseRules"]["futureRulesField"] = "external-change"
            return copy.deepcopy(self.settings)
        if method == "PATCH":
            self.patch_count += 1
            if self.fail_rollback and self.fail_after_commit and self.patch_count > 1:
                raise module.SubscriptionSettingsError("simulated rollback failure")
            self.settings.update({
                key: copy.deepcopy(value)
                for key, value in (body or {}).items()
                if key != "uuid"
            })
            if self.fail_after_commit and self.patch_count == 1:
                raise module.SubscriptionSettingsError("simulated timeout after commit")
            return copy.deepcopy(self.settings)
        raise AssertionError(method)


fake = FakePanel()

# Preset structures track the pinned eGamesAPI rule order and response types.
standard = module.build_preset(fake.settings, "standard", language="en")
assert len(standard["rules"]) == 4
assert [item["responseType"] for item in standard["rules"]] == [
    "BROWSER", "BROWSER", "BROWSER", "XRAY_BASE64"
]
assert standard["settings"]["disableSubscriptionAccessByPath"] is True
assert standard["settings"]["futureSettingsField"] == "preserve"
assert standard["futureRulesField"] == "preserve"

strict = module.build_preset(fake.settings, "strict", language="en")
strict_v2rayn = module.build_preset(fake.settings, "strict_v2rayn_base64", language="en")
assert len(strict["rules"]) == 8
assert [item["responseType"] for item in strict["rules"]] == [
    "XRAY_JSON", "MIHOMO", "SINGBOX", "XRAY_BASE64",
    "BROWSER", "BROWSER", "BROWSER", "STATUS_CODE_404",
]
assert strict["rules"][0]["conditions"][1]["headerName"] == "x-hwid"
assert strict["rules"][1]["responseType"] == "MIHOMO"
assert strict["rules"][-1]["conditions"] == []

assert len(strict_v2rayn["rules"]) == 9
assert [item["responseType"] for item in strict_v2rayn["rules"]] == [
    "XRAY_JSON", "MIHOMO", "SINGBOX", "XRAY_BASE64", "XRAY_BASE64",
    "BROWSER", "BROWSER", "BROWSER", "STATUS_CODE_404",
]
v2rayn_rule = strict_v2rayn["rules"][3]
assert v2rayn_rule["conditions"][0]["headerName"] == "user-agent"
assert v2rayn_rule["conditions"][0]["value"] == "^v2rayN/"
assert v2rayn_rule["responseModifications"] == {
    "ignoreServeJsonAtBaseSubscription": True,
    "disableHwidCheck": True,
}
assert strict_v2rayn["rules"][4]["conditions"][0]["value"].startswith("^(v2rayNG|")
assert strict_v2rayn["rules"][-1]["responseType"] == "STATUS_CODE_404"

allow_all = module.build_preset(fake.settings, "allow_all", language="en")
assert len(allow_all["rules"]) == 1
assert allow_all["rules"][0]["responseType"] == "XRAY_BASE64"
assert allow_all["settings"]["disableSubscriptionAccessByPath"] is True

# Only format-specific responses reach the five Subscription Template objects.
mapping = module.delivery_map({"responseRules": strict})
assert mapping["template_formats_reachable"] == ["mihomo", "singbox", "xray"]
assert mapping["generic_xray_base64_rule_count"] == 1
assert module.delivery_map({"responseRules": strict_v2rayn})["generic_xray_base64_rule_count"] == 2
assert mapping["browser_rule_count"] == 3
assert "stash" in mapping["template_formats_not_selected"]
disabled = copy.deepcopy(strict)
disabled["rules"][1]["enabled"] = False
assert "mihomo" not in module.delivery_map({"responseRules": disabled})["template_formats_reachable"]
only_base64 = {"version": "1", "rules": [allow_all["rules"][0]]}
assert module.delivery_map({"responseRules": only_base64})["template_formats_reachable"] == []
assert module.delivery_map({"responseRules": only_base64})["generic_xray_base64_rule_count"] == 1

# Preview makes no writes.
with tempfile.TemporaryDirectory() as temp:
    preview_api = FakePanel()
    preview = module.preview_preset(
        preview_api, "strict", language="en", api_call_fn=preview_api
    )
    assert preview["changed"] is True
    assert preview["new_rule_count"] == 8
    assert not any(call[0] == "PATCH" for call in preview_api.calls)

# A confirmed apply creates a protected backup and reads back the result.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    original = copy.deepcopy(api.settings)
    result = module.apply_preset(
        api, "strict", confirmed=True, language="en",
        backup_dir=Path(temp) / "backups", api_call_fn=api,
    )
    assert result["applied"] is True
    assert api.settings["responseRules"]["rules"] == strict["rules"]
    assert api.settings["responseRules"]["settings"]["disableSubscriptionAccessByPath"] is True
    assert api.settings["responseRules"]["futureRulesField"] == "preserve"
    assert api.settings["hwidSettings"] == original["hwidSettings"]
    assert api.settings["unrelatedSettings"] == original["unrelatedSettings"]
    patch = next(call for call in api.calls if call[0] == "PATCH")
    assert set(patch[2]) == {"uuid", "responseRules"}

    backup = Path(result["backup"])
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
    entries = module.list_backups(Path(temp) / "backups")
    assert len(entries) == 1 and entries[0]["rule_count"] == 0

    # Restore the saved Response Rules and preserve current unrelated fields.
    api.settings["unrelatedSettings"]["later"] = True
    restore = module.restore_backup(
        api, backup, confirmed=True,
        backup_dir=Path(temp) / "backups", api_call_fn=api,
    )
    assert restore["applied"] is True
    assert api.settings["responseRules"] == original["responseRules"]
    assert api.settings["hwidSettings"] == original["hwidSettings"]
    assert api.settings["unrelatedSettings"]["later"] is True
    assert len(module.list_backups(Path(temp) / "backups")) == 2

# Confirmation cannot be bypassed through the library API.
try:
    module.apply_preset(fake, "standard", confirmed=False, api_call_fn=fake)
except module.SubscriptionSettingsError as exc:
    assert "confirmation" in str(exc)
else:
    raise AssertionError("unconfirmed preset apply was accepted")

# Re-applying the active preset is idempotent and needs no PATCH or backup.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    module.apply_preset(
        api, "standard", confirmed=True,
        backup_dir=Path(temp) / "backups", api_call_fn=api,
    )
    before = api.patch_count
    result = module.apply_preset(
        api, "standard", confirmed=True,
        backup_dir=Path(temp) / "backups", api_call_fn=api,
    )
    assert result["applied"] is False
    assert api.patch_count == before
    assert len(module.list_backups(Path(temp) / "backups")) == 1

# HWID keeps unknown settings fields and enforces the supported 1..20 range.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    result = module.set_hwid_limit(
        api, 5, confirmed=True, backup_dir=Path(temp) / "backups", api_call_fn=api
    )
    assert result["applied"] is True
    assert api.settings["hwidSettings"]["enabled"] is True
    assert api.settings["hwidSettings"]["fallbackDeviceLimit"] == 5
    assert api.settings["hwidSettings"]["futureField"] == "preserve"
    module.disable_hwid(
        api, confirmed=True, backup_dir=Path(temp) / "backups", api_call_fn=api
    )
    assert api.settings["hwidSettings"]["enabled"] is False

for invalid in (0, 21, True, "3"):
    try:
        module.set_hwid_limit(fake, invalid, confirmed=True, api_call_fn=fake)
    except module.SubscriptionSettingsError:
        pass
    else:
        raise AssertionError(f"invalid HWID limit accepted: {invalid!r}")

# JSON-at-base and extra path settings do not disturb other Response Rules fields.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    module.apply_preset(
        api, "standard", confirmed=True,
        backup_dir=Path(temp) / "backups", api_call_fn=api,
    )
    before_rules = copy.deepcopy(api.settings["responseRules"])
    module.toggle_json_at_base(
        api, enabled=True, confirmed=True, backup_dir=Path(temp) / "backups", api_call_fn=api
    )
    assert api.settings["serveJsonAtBaseSubscription"] is True
    assert api.settings["responseRules"] == before_rules
    module.toggle_extra_paths(
        api, enabled=True, confirmed=True, backup_dir=Path(temp) / "backups", api_call_fn=api
    )
    assert api.settings["responseRules"]["settings"]["disableSubscriptionAccessByPath"] is False
    assert api.settings["responseRules"]["rules"] == before_rules["rules"]

# Do not open special paths before a Response Rules set exists.
api = FakePanel()
api.settings["responseRules"] = None
try:
    module.toggle_extra_paths(api, enabled=False, confirmed=True, api_call_fn=api)
except module.SubscriptionSettingsError as exc:
    assert "apply a Response Rules preset" in str(exc)
else:
    raise AssertionError("extra paths toggled without rules")

# Optimistic concurrency must refuse to overwrite a parallel Panel edit.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    api.mutate_on_read = True
    try:
        module.apply_preset(
            api, "standard", confirmed=True,
            backup_dir=Path(temp) / "backups", api_call_fn=api,
        )
    except module.SubscriptionSettingsError as exc:
        assert "changed after preview" in str(exc)
    else:
        raise AssertionError("concurrent Subscription Settings change was overwritten")
    assert not any(call[0] == "PATCH" for call in api.calls)

# Ambiguous timeout after Panel commit triggers compensation and verifies restore.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    original = copy.deepcopy(api.settings)
    api.fail_after_commit = True
    try:
        module.apply_preset(
            api, "standard", confirmed=True,
            backup_dir=Path(temp) / "backups", api_call_fn=api,
        )
    except module.SubscriptionSettingsError as exc:
        assert "attempted fields were restored" in str(exc)
        assert "Recovery backup:" in str(exc)
    else:
        raise AssertionError("ambiguous PATCH timeout was swallowed")
    assert api.settings == original
    assert api.patch_count == 2

# Incomplete compensation is reported as a recovery condition, not a success.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    api.fail_after_commit = True
    api.fail_rollback = True
    try:
        module.apply_preset(
            api, "standard", confirmed=True,
            backup_dir=Path(temp) / "backups", api_call_fn=api,
        )
    except module.SubscriptionSettingsError as exc:
        assert "rollback was incomplete" in str(exc)
        assert "Recovery backup:" in str(exc)
    else:
        raise AssertionError("incomplete rollback was reported as success")


# The menu uses ANSI colors only for a real TTY and respects NO_COLOR.
class _ColorTTY(io.StringIO):
    def isatty(self):
        return True

previous_no_color = module.os.environ.pop("NO_COLOR", None)
try:
    color_tty = _ColorTTY()
    with contextlib.redirect_stdout(color_tty):
        assert module._menu_color("menu", "1;36") == "\033[1;36mmenu\033[0m"
finally:
    if previous_no_color is not None:
        module.os.environ["NO_COLOR"] = previous_no_color
with contextlib.redirect_stdout(io.StringIO()):
    assert module._menu_color("menu", "1;36") == "menu"

# Terminal confirmation accepts only exact ASCII and safely rejects malformed bytes.
class _RawInput:
    def __init__(self, value):
        self.buffer = io.BytesIO(value)

old_stdin, old_stdout = module.sys.stdin, module.sys.stdout
try:
    module.sys.stdin = _RawInput(b"APPLY" + bytes([10]))
    module.sys.stdout = io.StringIO()
    assert module._read_confirmation("", "APPLY") is True
    module.sys.stdin = _RawInput(b"APPLY" + bytes([0xD0, 10]))
    assert module._read_confirmation("", "APPLY") is False
    module.sys.stdin = _RawInput(b"bad" + bytes([0xD0, 10]))
    assert "\ufffd" in module._read_line("")
finally:
    module.sys.stdin, module.sys.stdout = old_stdin, old_stdout

# Ctrl+C in the interactive menu is a clean cancellation, not a traceback.
original_menu = module.interactive_menu
module.interactive_menu = lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt())
interrupt_output = io.StringIO()
try:
    with mock_patch.dict(module.os.environ, {"SD_LANGUAGE": "en"}):
        with contextlib.redirect_stderr(interrupt_output):
            assert module.main(["menu"]) == 130
finally:
    module.interactive_menu = original_menu
assert "cancelled" in interrupt_output.getvalue().lower()

# Ctrl+C after a Subscription Settings PATCH starts still triggers compensation.
with tempfile.TemporaryDirectory() as temp:
    api = FakePanel()
    original = copy.deepcopy(api.settings)
    interrupted = [False]

    def interrupt_once(panel, method, path, body=None):
        if method == "PATCH" and not interrupted[0]:
            interrupted[0] = True
            api.settings.update({
                key: copy.deepcopy(value)
                for key, value in (body or {}).items()
                if key != "uuid"
            })
            raise KeyboardInterrupt
        return api(panel, method, path, body)

    try:
        module.apply_preset(
            api,
            "standard",
            confirmed=True,
            backup_dir=Path(temp) / "backups",
            api_call_fn=interrupt_once,
        )
    except module.SubscriptionSettingsError as exc:
        assert "attempted fields were restored" in str(exc)
    else:
        raise AssertionError("interrupted Subscription Settings PATCH was not reported")
    assert api.settings == original

# Status output remains bilingual in both CLI modes.
_original_language = module.os.environ.get("SD_LANGUAGE")
try:
    for language, expected_title, expected_rules in (
        ("ru", "СОСТОЯНИЕ ПОДПИСОК", "Response Rules:"),
        ("en", "SUBSCRIPTION SETTINGS", "Response Rules:"),
    ):
        module.os.environ["SD_LANGUAGE"] = language
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            module._print_status(fake.settings)
        rendered = output.getvalue()
        assert expected_title in rendered
        assert expected_rules in rendered
        if language == "ru":
            assert "Дополнительные пути: заблокированы" in rendered
            assert "Доступные форматы шаблонов:" in rendered
            assert "Extra paths:" not in rendered
        else:
            assert "Extra paths: blocked" in rendered
            assert "Template formats reachable:" in rendered
            assert "Дополнительные пути:" not in rendered
finally:
    if _original_language is None:
        module.os.environ.pop("SD_LANGUAGE", None)
    else:
        module.os.environ["SD_LANGUAGE"] = _original_language

print("Subscription Settings preset, delivery-map, backup, rollback and interrupt tests passed.")
