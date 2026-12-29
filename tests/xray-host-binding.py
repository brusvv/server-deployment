#!/usr/bin/env python3
"""Fixture and fault-injection tests for automatic Xray Host binding."""
from __future__ import annotations

import importlib.util
import json
from copy import deepcopy
import os
import subprocess
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from routing.whitelist import api as whitelist_api
from routing.whitelist import host_binding

PROFILE = "11111111-1111-4111-8111-111111111111"
HOST = "22222222-2222-4222-8222-222222222222"
INBOUND = "33333333-3333-4333-8333-333333333333"
TEMPLATE = "44444444-4444-4444-8444-444444444444"
PANEL = {"url": "https://panel.example.test", "token": "fixture"}


def host(**changes):
    value = {
        "uuid": HOST,
        "remark": "Foreign Host",
        "isDisabled": False,
        "isHidden": False,
        "inbound": {
            "configProfileUuid": PROFILE,
            "configProfileInboundUuid": INBOUND,
        },
        "excludeFromSubscriptionTypes": [],
        "xrayJsonTemplateUuid": None,
    }
    value.update(changes)
    return value


def fixture(initial_host=None):
    state = {
        "hosts": [initial_host if initial_host is not None else host()],
        "template": {
            "templateJson": {
                "outbounds": [
                    {"tag": "direct", "protocol": "freedom"},
                    {"tag": "block", "protocol": "blackhole"},
                ],
                "routing": {"rules": [{"type": "field", "outboundTag": "direct"}]},
                "remnawave": {"existingDirective": True, "addVirtualHostAsOutbound": False},
            }
        },
        "fail_host_patch": False,
        "concurrent_template_edit": False,
        "concurrent_host_edit_on_template_patch": False,
    }
    target = whitelist_api.DiscoveredTemplate(
        format="xray", uuid=TEMPLATE, name="Default", template_type="XRAY_JSON"
    )

    def api_call(panel, method, path, body=None, **kwargs):
        if method == "GET" and path == "/api/hosts":
            return state["hosts"]
        if method == "PATCH" and path == "/api/subscription-templates":
            state["template"].update(deepcopy(body))
            if state["concurrent_host_edit_on_template_patch"]:
                state["hosts"][0]["xrayJsonTemplateUuid"] = "55555555-5555-4555-8555-555555555555"
            return {}
        if method == "PATCH" and path == "/api/hosts":
            if state["fail_host_patch"]:
                if state["concurrent_template_edit"]:
                    state["template"]["templateJson"]["routing"]["rules"].append(
                        {"type": "field", "outboundTag": "operator-edit"}
                    )
                raise RuntimeError("injected Host PATCH failure")
            found = next(item for item in state["hosts"] if item["uuid"] == body["uuid"])
            found.update(deepcopy({key: value for key, value in body.items() if key != "uuid"}))
            return {}
        raise AssertionError((method, path, body))

    patches = (
        patch.object(host_binding.whitelist_api, "_load_panel_credentials", return_value=PANEL),
        patch.object(host_binding.whitelist_api, "load_template_selectors", return_value={}),
        patch.object(host_binding.whitelist_api, "load_xray_proxy_tag", return_value=None),
        patch.object(host_binding.whitelist_api, "discover_templates", return_value={"xray": target}),
        patch.object(host_binding.whitelist_api, "_get_template", side_effect=lambda *a, **k: state["template"]),
        patch.object(host_binding.whitelist_api, "_api_call", side_effect=api_call),
    )
    return state, patches


def run_with_fixture(initial_host=None, callback=None):
    state, patches = fixture(initial_host)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        return state, callback(state) if callback else None


def main():
    cli_help = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "whitelist" / "host_binding_cli.py"), "--help"],
        cwd=tempfile.gettempdir(), capture_output=True, text=True, check=False,
    )
    assert cli_help.returncode == 0, cli_help.stderr
    assert "config-profile-uuid" in cli_help.stdout

    state, plan = run_with_fixture(callback=lambda _: host_binding.build_plan(PROFILE))
    assert plan["host"]["uuid"] == HOST
    assert plan["template_after"]["templateJson"]["remnawave"] == {
        "existingDirective": True, "addVirtualHostAsOutbound": True
    }
    assert plan["template_after"]["templateJson"]["routing"] == state["template"]["templateJson"]["routing"]
    assert plan["changed"] is True

    # Re-running after a verified apply is idempotent and creates no second backup.
    state, patches = fixture(host(xrayJsonTemplateUuid=TEMPLATE))
    state["template"]["templateJson"]["remnawave"]["addVirtualHostAsOutbound"] = True
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        current_plan = host_binding.build_plan(PROFILE)
        assert current_plan["changed"] is False
        current_result = host_binding.apply(PROFILE, confirmed=True)
    assert current_result["mode"] == "XRAY_HOST_BINDING_ALREADY_CURRENT"

    # A configured static proxy is already sufficient; the Host workflow is a no-op.
    state, patches = fixture()
    state["template"]["templateJson"]["outbounds"].append(
        {"tag": "proxy", "protocol": "vless"}
    )
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        static_preview = host_binding.preview(PROFILE)
    assert static_preview["status"] == "NOT_REQUIRED"
    assert static_preview["host"] is None

    # The documented combination of a virtual Host and proxy-prefixed injectHosts is valid.
    state, patches = fixture()
    state["template"]["templateJson"]["remnawave"]["injectHosts"] = [
        {"selector": {"type": "uuids", "values": [HOST]}, "tagPrefix": "proxy"}
    ]
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        composed_plan = host_binding.build_plan(PROFILE)
    composed_directives = composed_plan["template_after"]["templateJson"]["remnawave"]
    assert composed_directives["addVirtualHostAsOutbound"] is True
    assert composed_directives["injectHosts"][0]["tagPrefix"] == "proxy"

    # A static proxy plus an injectHosts group using the same tag is ambiguous.
    state, patches = fixture()
    state["template"]["templateJson"]["outbounds"].append(
        {"tag": "proxy", "protocol": "vless"}
    )
    state["template"]["templateJson"]["remnawave"]["injectHosts"] = [
        {"selector": {"type": "uuids", "values": [HOST]}, "tagPrefix": "proxy"}
    ]
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        try:
            host_binding.build_plan(PROFILE)
        except whitelist_api.WhitelistAPIError as exc:
            assert "multiple sources" in str(exc)
        else:
            raise AssertionError("static and injected proxy sources were accepted")

    for bad in (
        {"isDisabled": True},
        {"isHidden": True},
        {"excludeFromSubscriptionTypes": ["XRAY_JSON"]},
        {"excludeFromSubscriptionTypes": None},
        {"inbound": {"configProfileUuid": PROFILE, "configProfileInboundUuid": None}},
    ):
        try:
            run_with_fixture(host(**bad), lambda _: host_binding.build_plan(PROFILE))
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError(f"ineligible Host was accepted: {bad}")

    missing_template_field = host()
    del missing_template_field["xrayJsonTemplateUuid"]
    try:
        run_with_fixture(missing_template_field, lambda _: host_binding.build_plan(PROFILE))
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("Host with an unknown template before-image was accepted")

    for hosts in ([], [host(), host(remark="duplicate")]):
        state, patches = fixture()
        state["hosts"] = hosts
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            try:
                host_binding.build_plan(PROFILE)
            except whitelist_api.WhitelistAPIError:
                pass
            else:
                raise AssertionError("zero/multiple Host candidates were accepted")

    # Successful apply: both resources are patched and read back.
    with tempfile.TemporaryDirectory() as temp:
        state, patches = fixture()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            preview = host_binding.preview(PROFILE)
            result = host_binding.apply(
                PROFILE, confirmed=True, expected_plan_sha256=preview["plan_sha256"],
                backup_dir=temp,
            )
            backup = Path(result["backup"])
            assert backup.name.startswith("xray-host-binding-")
            assert backup.is_file() and stat.S_IMODE(backup.stat().st_mode) == 0o600
            document = json.loads(backup.read_text())
            assert document["kind"] == host_binding.BACKUP_KIND
            assert document["host"]["before"]["xrayJsonTemplateUuid"] is None
            rolled_back = host_binding.rollback(backup, confirmed=True)
            assert rolled_back["mode"] == "XRAY_HOST_BINDING_ROLLED_BACK"
            already_rolled_back = host_binding.rollback(backup, confirmed=True)
            assert already_rolled_back["mode"] == "XRAY_HOST_BINDING_ALREADY_ROLLED_BACK"
        assert result["read_back_verified"] is True
        assert state["hosts"][0]["xrayJsonTemplateUuid"] is None
        assert state["template"]["templateJson"]["remnawave"]["addVirtualHostAsOutbound"] is False

    # A failed Host PATCH compensates the already-written template to its before-image.
    with tempfile.TemporaryDirectory() as temp:
        state, patches = fixture()
        state["fail_host_patch"] = True
        original = state["template"]["templateJson"].copy()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            try:
                host_binding.apply(PROFILE, confirmed=True, backup_dir=temp)
            except whitelist_api.WhitelistAPIError as exc:
                assert "recovery backup retained" in str(exc)
            else:
                raise AssertionError("injected Host PATCH failure was ignored")
        assert state["template"]["templateJson"] == original
        assert state["hosts"][0]["xrayJsonTemplateUuid"] is None

    # A Host edit between the two resource PATCH operations is detected before Host PATCH.
    with tempfile.TemporaryDirectory() as temp:
        state, patches = fixture()
        state["concurrent_host_edit_on_template_patch"] = True
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            try:
                host_binding.apply(PROFILE, confirmed=True, backup_dir=temp)
            except whitelist_api.WhitelistAPIError as exc:
                assert "Host changed immediately before PATCH" in str(exc)
            else:
                raise AssertionError("concurrent Host edit was overwritten")
        assert state["hosts"][0]["xrayJsonTemplateUuid"] == "55555555-5555-4555-8555-555555555555"
        assert state["template"]["templateJson"]["remnawave"]["addVirtualHostAsOutbound"] is False

    # A concurrent operator edit defeats compensation CAS and is preserved.
    with tempfile.TemporaryDirectory() as temp:
        state, patches = fixture()
        state["fail_host_patch"] = True
        state["concurrent_template_edit"] = True
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            try:
                host_binding.apply(PROFILE, confirmed=True, backup_dir=temp)
            except whitelist_api.WhitelistAPIError as exc:
                assert "compensation incomplete" in str(exc)
                assert "content-CAS refused rollback" in str(exc)
            else:
                raise AssertionError("concurrent template edit did not block compensation")
            backup = next(Path(temp).glob("xray-host-binding-*.json"))
            try:
                host_binding.rollback(backup, confirmed=True)
            except whitelist_api.WhitelistAPIError as exc:
                assert "no longer matches" in str(exc)
            else:
                raise AssertionError("manual rollback overwrote a concurrent operator edit")
        rules = state["template"]["templateJson"]["routing"]["rules"]
        assert any(item.get("outboundTag") == "operator-edit" for item in rules)
        assert state["template"]["templateJson"]["remnawave"]["addVirtualHostAsOutbound"] is True

    # Stale preview fingerprints fail before the first PATCH.
    state, patches = fixture()
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        try:
            host_binding.apply(PROFILE, confirmed=True, expected_plan_sha256="0" * 64)
        except whitelist_api.WhitelistAPIError as exc:
            assert "changed after preview" in str(exc)
        else:
            raise AssertionError("stale plan was accepted")

    print("Xray Host binding workflow tests passed.")


if __name__ == "__main__":
    main()
