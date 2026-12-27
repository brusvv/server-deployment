#!/usr/bin/env python3
import contextlib, importlib.util, io, json, os, sys, tempfile
from pathlib import Path
from unittest.mock import patch

_original_language = os.environ.get("SD_LANGUAGE")
os.environ["SD_LANGUAGE"] = "en"
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("warp_masque",ROOT/"lib"/"warp_masque.py")
wm=importlib.util.module_from_spec(spec); sys.modules[spec.name]=wm; spec.loader.exec_module(wm)
cfg=dict(wm.DEFAULTS)
assert wm.paths(cfg)["shared_panel"] == wm.remnawave_api.DEFAULT_STATE_FILE

# Legacy/manual panel-api.json must not bypass managed API-token migration.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(cfg)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    local_cfg["REMNAWAVE_API_STATE_FILE"] = str(Path(temp) / "remnawave" / "api.json")
    panel_path = wm.paths(local_cfg)["panel"]
    wm.save_json(panel_path, {"url": "http://127.0.0.1:3000", "token": "legacy-token"})
    migrated = {"url": "http://127.0.0.1:3000", "token": "managed-token",
                "tokenSource": "server-deployment"}
    with patch.object(wm, "configure_panel", return_value=migrated) as configure:
        assert wm.get_panel(local_cfg) == migrated
        configure.assert_called_once_with(local_cfg)
    wm.save_json(panel_path, migrated)
    with patch.object(wm, "panel_call", return_value={"configProfiles": []}) as validate:
        with patch.object(wm, "configure_panel") as configure:
            assert wm.get_panel(local_cfg) == migrated
            validate.assert_called_once_with(migrated, "GET", "/api/config-profiles")
            configure.assert_not_called()


# Managed tokens are reused while valid, refreshed after 401/403, but not
# replaced for transient network/server failures.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(cfg)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    local_cfg["REMNAWAVE_API_STATE_FILE"] = str(Path(temp) / "remnawave" / "api.json")
    managed = {"url": "http://127.0.0.1:3000", "token": "managed-token",
               "tokenSource": "server-deployment"}
    wm.save_json(wm.paths(local_cfg)["panel"], managed)
    with patch.object(wm, "panel_call", return_value={"configProfiles": []}) as call:
        assert wm.get_panel(local_cfg) == managed
        call.assert_called_once_with(managed, "GET", "/api/config-profiles")
    with patch.object(wm, "panel_call", side_effect=wm.PanelAuthError("HTTP 401")):
        with patch.object(wm, "configure_panel", return_value={"token": "renewed"}) as configure:
            assert wm.get_panel(local_cfg) == {"token": "renewed"}
            configure.assert_called_once_with(local_cfg)
    with patch.object(wm, "panel_call", side_effect=wm.WarpError("API request failed: timeout")):
        with patch.object(wm, "configure_panel") as configure:
            try:
                wm.get_panel(local_cfg)
            except wm.WarpError as exc:
                assert "timeout" in str(exc)
            else:
                raise AssertionError("transient API failure was swallowed")
            configure.assert_not_called()

# Local Remnawave Backend access mirrors eGamesAPI's ProxyCheckMiddleware headers.
local_url, is_local = wm.normalize_panel_url("http://127.0.0.1:3000")
assert local_url == "http://127.0.0.1:3000" and is_local
assert wm.normalize_panel_url("http://localhost:3000")[1] is True
assert wm.normalize_panel_url("http://[::1]:3000")[1] is True
assert wm.normalize_panel_url("https://panel.example.com")[1] is False
for invalid_url in ("http://panel.example.com", "ftp://127.0.0.1:3000",
                    "https://user:pass@panel.example.com", "https://panel.example.com/path",
                    "https://panel.example.com/?token=secret", "http://localhost.evil.example:3000"):
    try: wm.normalize_panel_url(invalid_url)
    except wm.WarpError: pass
    else: raise AssertionError(f"unsafe Panel API URL accepted: {invalid_url}")

local_headers = wm.panel_headers({"url": "http://127.0.0.1:3000", "token": "test-token"})
assert local_headers["Authorization"] == "Bearer test-token"
assert local_headers["X-Forwarded-For"] == "127.0.0.1"
assert local_headers["X-Forwarded-Proto"] == "https"
assert local_headers["X-Remnawave-Client-Type"] == "browser"
remote_headers = wm.panel_headers({"url": "https://panel.example.com", "token": "test-token"})
assert "X-Forwarded-For" not in remote_headers
assert "X-Forwarded-Proto" not in remote_headers
assert "X-Remnawave-Client-Type" not in remote_headers

# Verify panel_call routes local requests through the expected URL and headers.
with patch.object(wm, "http_json", return_value={"response": {"ok": True}}) as request:
    assert wm.panel_call({"url": "http://127.0.0.1:3000/", "token": "test-token"},
                         "GET", "/api/config-profiles") == {"ok": True}
    args = request.call_args.args
    assert args[0] == "http://127.0.0.1:3000/api/config-profiles"
    assert args[2]["X-Forwarded-Proto"] == "https"

# API-token creation uses the Panel scope catalog to request Config Profile permissions,
# then validates and stores the token with 0600 permissions.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(cfg)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    local_cfg["REMNAWAVE_API_STATE_FILE"] = str(Path(temp) / "remnawave" / "api.json")
    admin_jwt = "eyJhbGciOiJub25lIn0.eyJyb2xlIjoiQURNSU4ifQ.sig"
    calls = []
    def fake_http(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"): return {"response": {"accessToken": admin_jwt}}
        if url.endswith("/api/tokens/scopes"):
            return {"response": {"wildcard": "*", "resources": [{"resource": "config-profiles", "resourceScopes": ["config-profiles:read", "config-profiles:write"], "endpoints": [
                {"key": "config-profiles:list", "kind": "read", "method": "GET", "path": "/config-profiles", "description": "List profiles"},
                {"key": "config-profiles:get", "kind": "read", "method": "GET", "path": "/config-profiles/{uuid}", "description": "Get profile"},
                {"key": "config-profiles:update", "kind": "write", "method": "PATCH", "path": "/config-profiles", "description": "Update profile"}
            ]}]}}
        if url.endswith("/api/tokens"): return {"response": {"uuid": "550e8400-e29b-41d4-a716-446655440000", "token": "new-api-token"}}
        if url.endswith("/api/config-profiles"): return {"response": {"configProfiles": [{"uuid": "profile-1"}]}}
        raise AssertionError((url, method))
    with patch("builtins.input", side_effect=["", "admin"]), \
         patch.object(wm.getpass, "getpass", return_value="admin-password"), \
         patch.object(wm, "http_json", side_effect=fake_http):
        saved = wm.configure_panel(local_cfg)
    assert saved == {
        "url": "http://127.0.0.1:3000",
        "token": "new-api-token",
        "tokenSource": "server-deployment",
        "tokenUuid": "550e8400-e29b-41d4-a716-446655440000",
        "scopes": ["config-profiles:list", "config-profiles:get", "config-profiles:update"],
        "consumers": ["config-profiles"],
    }
    assert calls[0][0].endswith("/api/auth/login") and calls[0][1] == "POST"
    mint = next(call for call in calls if call[0].endswith("/api/tokens"))
    assert mint[1] == "POST" and mint[3] == {"name": "server-deployment", "expiresInDays": 365, "scopes": ["config-profiles:list", "config-profiles:get", "config-profiles:update"]}
    assert mint[2]["Authorization"] == "Bearer " + admin_jwt
    assert calls[-1][0].endswith("/api/config-profiles")
    stored = wm.paths(local_cfg)["shared_panel"]
    assert json.loads(stored.read_text()) == saved
    assert os.stat(stored).st_mode & 0o777 == 0o600
    assert os.stat(stored.parent).st_mode & 0o777 == 0o700
assert wm.jwt_role(admin_jwt) == "ADMIN"
assert wm.jwt_role("not-a-jwt") is None
assert wm.parse_yes_no("y") is True
assert wm.parse_yes_no("yes") is True
assert wm.parse_yes_no("Y") is True
assert wm.parse_yes_no("n") is False
assert wm.parse_yes_no("no") is False
assert wm.parse_yes_no("") is False
for localized_alias in ("д", "да", "т", "нет"):
    assert wm.parse_yes_no(localized_alias) is None
# Authentication failures and malformed token responses must fail closed.
non_admin_jwt = "eyJhbGciOiJub25lIn0.eyJyb2xlIjoiVVNFUiJ9.sig"
with patch("builtins.input", return_value="admin"), \
     patch.object(wm.getpass, "getpass", return_value="password"), \
     patch.object(wm, "http_json", return_value={"response": {"accessToken": non_admin_jwt}}) as request:
    try:
        wm.create_panel_api_token("http://127.0.0.1:3000", True)
    except wm.WarpError as exc:
        assert "administrator access token" in str(exc)
    else:
        raise AssertionError("non-admin JWT accepted for API token creation")
    request.assert_called_once()
with patch("builtins.input", return_value="admin"), \
     patch.object(wm.getpass, "getpass", return_value="password"), \
     patch.object(wm, "http_json", side_effect=[
         {"response": {"accessToken": admin_jwt}},
        {"response": {"wildcard": "*", "resources": [{"resource": "config-profiles", "resourceScopes": ["config-profiles:read", "config-profiles:write"], "endpoints": [
            {"key": "config-profiles:list", "kind": "read", "method": "GET", "path": "/config-profiles", "description": "List profiles"},
            {"key": "config-profiles:get", "kind": "read", "method": "GET", "path": "/config-profiles/{uuid}", "description": "Get profile"},
            {"key": "config-profiles:update", "kind": "write", "method": "PATCH", "path": "/config-profiles", "description": "Update profile"}
        ]}] }},
         {"response": {"uuid": "550e8400-e29b-41d4-a716-446655440000"}},
         {},
     ]):
    try:
        wm.create_panel_api_token("http://127.0.0.1:3000", True)
    except wm.WarpError as exc:
        assert "Panel returned no token" in str(exc)
    else:
        raise AssertionError("missing API token accepted")
with patch("builtins.input", return_value=""), patch.object(wm.getpass, "getpass", return_value=""):
    try:
        wm.create_panel_api_token("http://127.0.0.1:3000", True)
    except wm.WarpError as exc:
        assert "login and password are required" in str(exc)
    else:
        raise AssertionError("empty administrator credentials accepted")
# Read-only profile inspection validates GET response and never prints raw secrets.
profile_fixture = {
    "uuid": "profile-uuid", "name": "Fixture", "nodes": [{"name": "Node A", "uuid": "node-uuid"}],
    "config": {
        "inbounds": [{"tag": "vless-in", "protocol": "vless", "port": 443,
                      "settings": {"privateKey": "DO_NOT_PRINT_INBOUND_SECRET"}}],
        "outbounds": [{"tag": "DIRECT", "protocol": "freedom",
                       "settings": {"secret": "DO_NOT_PRINT_OUTBOUND_SECRET"}}],
        "routing": {"rules": [{"type": "field", "domain": ["domain:example.com"], "outboundTag": "DIRECT"}]},
    },
}
with patch.object(wm, "get_profile", return_value=profile_fixture) as get_profile:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        inspected = wm.inspect_profile({"url": "http://127.0.0.1:3000", "token": "unused"}, "profile-uuid")
    assert inspected is profile_fixture
    get_profile.assert_called_once()
    rendered = output.getvalue()
    assert "Fixture" in rendered and "vless-in" in rendered and "DIRECT" in rendered
    assert "domain=domain:example.com" in rendered and "outboundTag=DIRECT" in rendered
    assert "DO_NOT_PRINT" not in rendered and "privateKey" not in rendered and "secret" not in rendered
    assert wm.tr("Secrets and raw config values were not displayed; no changes were made.") in rendered

creds={"privateKey":"PRIVATE","publicKey":"PUBLIC","address":["172.16.0.2/32"],"endpoint":"162.159.198.2"}
out=wm.build_outbound(creds,cfg,"h2")
assert out["protocol"]=="masque"
assert out["streamSettings"]["network"]=="masque"
assert "method" not in out["streamSettings"]
assert out["streamSettings"]["security"]=="tls"
assert "warp" in out["streamSettings"]["masqueSettings"]
assert out["streamSettings"]["tlsSettings"]["alpn"]==["h2"]
assert wm.build_outbound(creds,cfg,"h3")["streamSettings"]["tlsSettings"]["alpn"]==["h3"]
assert wm.build_rule("all","warp-masque")=={"type":"field","outboundTag":"warp-masque"}
assert wm.build_rule("domains","warp-masque",["example.com"])["domain"]==["domain:example.com"]
rules=[{"type":"field","ip":["geoip:private"],"outboundTag":"BLOCK"},{"type":"field","outboundTag":"DIRECT"}]
wm.insert_before_fallback(rules,wm.build_rule("all","warp-masque"))
assert rules[1]["outboundTag"]=="warp-masque" and rules[2]["outboundTag"]=="DIRECT"
assert wm.endpoint_host("162.159.198.2:0")=="162.159.198.2"
assert wm.endpoint_host("[2606:4700:103::2]:0")=="2606:4700:103::2"
assert wm.endpoint_host("not-an-ip:443")==""
assert wm.validate_domains("example.com, sub.example.org")==["example.com","sub.example.org"]

# Declining the optional setup with a supported negative answer and undecodable bytes is safe.
tty = type("TTY", (), {"isatty": lambda self: True})()
with patch.object(wm.sys, "stdin", tty), patch("builtins.input", return_value="n"), patch.object(wm, "enable_flow") as enable:
    assert wm.initial(cfg) == 10
    enable.assert_not_called()
with patch.object(wm.sys, "stdin", tty), patch("builtins.input", side_effect=UnicodeDecodeError("utf-8", bytes([0xd1]), 0, 1, "invalid start byte")), patch.object(wm, "enable_flow") as enable:
    assert wm.initial(cfg) == 10
    enable.assert_not_called()
with patch.object(wm.sys, "stdin", tty), patch("builtins.input", side_effect=["maybe", "n"]), patch.object(wm, "enable_flow") as enable:
    assert wm.initial(cfg) == 10
    enable.assert_not_called()

try: wm.validate_domains("https://example.com/path")
except wm.WarpError: pass
else: raise AssertionError("invalid domain accepted")

# Confirming the optional setup invokes the flow only after an explicit yes.
# enable_flow is mocked so this test cannot register a device or modify a Panel profile.
with patch.object(wm.sys, "stdin", tty), patch("builtins.input", return_value="y"), patch.object(wm, "enable_flow") as enable:
    assert wm.initial(cfg) == 0
    enable.assert_called_once_with(cfg)

print("WARP MASQUE unit tests passed.")

# WARP manager menu colors and Ctrl+C handling.
class _TTYOutput(io.StringIO):
    def isatty(self):
        return True

colored_menu = _TTYOutput()
with patch.object(wm.sys, "stdout", colored_menu), patch.dict(wm.os.environ, {}, clear=True):
    wm.menu_option(1, "Configure Remnawave API")
rendered_menu = colored_menu.getvalue()
assert f"{chr(27)}[1;36m1.{chr(27)}[0m" in rendered_menu
assert f"{chr(27)}[1;37mConfigure Remnawave API{chr(27)}[0m" in rendered_menu

cancel_output = _TTYOutput()
with patch.object(wm, "main", side_effect=KeyboardInterrupt), \
     patch.object(wm.sys, "stdout", cancel_output):
    assert wm.cli() == 130
assert wm.tr("Cancelled by Ctrl+C. Returning to the shell.") in cancel_output.getvalue()


# WARP manager actions are contextual: Disable is only available after selecting
# a live, manager-owned profile, not in the top-level menu alongside Add/Enable.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    wm.save_json(wm.paths(local_cfg)["creds"], {
        "privateKey": "PRIVATE", "publicKey": "PUBLIC",
        "address": ["172.16.0.2/32"], "endpoint": "162.159.198.2"
    })
    route_rule = {"type": "field", "outboundTag": local_cfg["WARP_MASQUE_TAG"]}
    outbound = wm.build_outbound(wm.read_json(wm.paths(local_cfg)["creds"], {}), local_cfg, "h2")
    wm.save_json(wm.paths(local_cfg)["managed"], {
        "profile-1": {
            "profileName": "Managed profile", "outbound": outbound,
            "rule": route_rule, "transport": "h2", "routeMode": "all", "domains": []
        }
    })
    live_profile = {
        "uuid": "profile-1", "name": "Managed profile",
        "config": {"outbounds": [outbound], "routing": {"rules": [route_rule]}},
        "nodes": [{"name": "Node A", "uuid": "node-a"}]
    }
    output = _TTYOutput()
    with patch.object(wm.sys, "stdout", output):
        with patch.object(wm, "get_panel", return_value={"url": "http://127.0.0.1:3000", "token": "test"}):
            with patch.object(wm, "get_profile", return_value=live_profile):
                with patch.dict(wm.os.environ, {"SD_LANGUAGE": "en"}, clear=True):
                    with patch("builtins.input", side_effect=["4", "1", "0", "0"]):
                        wm.menu(local_cfg)
    rendered = output.getvalue()
    top_menu, profile_menu = rendered.split("Managed WARP profiles", 1)
    assert "Add WARP to Config Profile" in top_menu
    assert "Manage active WARP profiles" in top_menu
    assert "Disable WARP in Config Profile" not in top_menu
    assert "Disable WARP in Config Profile" in profile_menu
    assert "Changed outside this manager" not in profile_menu

# A drifted profile is read-only in the manager submenu: it must not offer Disable.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    wm.save_json(wm.paths(local_cfg)["managed"], {
        "profile-1": {"profileName": "Drifted profile", "outbound": {"tag": "warp-masque"}, "rule": None}
    })
    drift_profile = {
        "uuid": "profile-1", "name": "Drifted profile",
        "config": {"outbounds": [{"tag": "warp-masque", "protocol": "manual"}], "routing": {"rules": []}}
    }
    with patch.object(wm, "get_profile", return_value=drift_profile):
        state, _ = wm.managed_profile_state({"url": "unused"}, "profile-1", local_cfg)
        assert state == "DRIFT"

# The selected language is shared with the installer and can be found from a direct sudo launch.
with tempfile.TemporaryDirectory() as temp:
    language_dir = Path(temp) / ".config" / "server-deployment"
    language_dir.mkdir(parents=True)
    (language_dir / "selected_language").write_text("ru\n", encoding="utf-8")
    assert wm.resolve_language({"HOME": temp}) == "ru"
    assert wm.resolve_language({"HOME": temp, "SD_LANGUAGE": "en"}) == "en"

# The complete WARP menu uses the saved Russian language and colors both heading rules.
localized_output = _TTYOutput()
with tempfile.TemporaryDirectory() as temp:
    localized_cfg = dict(wm.DEFAULTS)
    localized_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    localized_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    with patch.object(wm.sys, "stdout", localized_output):
        with patch.dict(wm.os.environ, {"SD_LANGUAGE": "ru"}, clear=True):
            with patch("builtins.input", return_value="0"):
                wm.menu(localized_cfg)
localized = localized_output.getvalue()
assert "Управление Cloudflare WARP / MASQUE" in localized
assert "Добавить WARP в Config Profile" in localized
assert "Отключить WARP в Config Profile" not in localized
assert "Назад" in localized and "Back" not in localized
assert f"{chr(27)}[1;36m╰" in localized

# User-facing validation and confirmation strings use the shared language.
try:
    os.environ["SD_LANGUAGE"] = "ru"
    assert wm.tr("Transport must be h2 or h3") == "Транспорт должен быть h2 или h3."
    assert wm.tr("Confirm this is the local VPS Node. Type LOCAL: ").endswith("Введите LOCAL: ")
    assert wm.tr("Cannot verify Xray-core version locally or in a Remnawave Node container; refusing to apply MASQUE.").startswith("Не удалось проверить")
    assert wm.tr("ERROR") == "ОШИБКА"
    os.environ["SD_LANGUAGE"] = "en"
    assert wm.tr("Transport must be h2 or h3") == "Transport must be h2 or h3"
    assert wm.tr("Confirm this is the local VPS Node. Type LOCAL: ").endswith("Type LOCAL: ")
finally:
    if _original_language is None:
        os.environ.pop("SD_LANGUAGE", None)
    else:
        os.environ["SD_LANGUAGE"] = _original_language


# WARP profile mutations are journaled before Panel PATCH and reconciled by GET.
def _warp_transaction_fixture(local_cfg, profile_uuid="profile-transaction"):
    remote = {
        "uuid": profile_uuid,
        "name": "Transaction fixture",
        "nodes": [{"name": "Node A", "uuid": "node-a"}],
        "config": {"outbounds": [], "routing": {"rules": []}},
    }
    return remote


def _warp_deepcopy(value):
    return json.loads(json.dumps(value))


def _warp_fake_api(remote, fail_after_apply=False):
    calls = []
    def call(panel, method, path, body=None):
        calls.append((method, path))
        if method == "PATCH":
            assert path == "/api/config-profiles"
            remote["config"] = _warp_deepcopy(body["config"])
            if fail_after_apply:
                raise wm.WarpError("simulated lost PATCH response")
        return {"ok": True}
    return call, calls


def _warp_update(local_cfg, remote, api_call, get_profile_fn):
    creds = {
        "privateKey": "PRIVATE", "publicKey": "PUBLIC",
        "address": ["172.16.0.2/32"], "endpoint": "162.159.198.2",
    }
    with patch.object(wm, "require_xray"), \
         patch.object(wm, "confirm_single_node_scope"), \
         patch.object(wm, "backup_profile"), \
         patch.object(wm, "panel_call", side_effect=api_call), \
         patch.object(wm, "get_profile", side_effect=get_profile_fn):
        wm.update_profile({"url": "fixture"}, remote["uuid"], creds, local_cfg, "none", [])


# A Panel edit made while the operator confirms must not be overwritten.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote)
    reads = {"count": 0}
    def edited_after_first_read(panel, uuid):
        reads["count"] += 1
        snapshot = _warp_deepcopy(remote)
        if reads["count"] == 1:
            remote["config"]["outbounds"].append({"tag": "operator-added"})
        return snapshot
    try:
        _warp_update(local_cfg, remote, api, edited_after_first_read)
    except wm.WarpError as exc:
        assert "since it was read" in str(exc) or "изменился" in str(exc), exc
    else:
        raise AssertionError("stale Config Profile snapshot was published")
    assert calls == [] and remote["config"]["outbounds"] == [{"tag": "operator-added"}]
    assert not wm._profile_transaction_paths(local_cfg, remote["uuid"])[0].exists()


# Normal update commits managed state only after read-back and clears its journal.# Normal update commits managed state only after read-back and clears its journal.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote)
    _warp_update(local_cfg, remote, api, lambda panel, uuid: _warp_deepcopy(remote))
    saved = wm.read_json(wm.paths(local_cfg)["managed"], {})
    assert remote["uuid"] in saved and saved[remote["uuid"]]["outbound"]["tag"] == "warp-masque"
    journal, lock = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert not journal.exists() and lock.exists()
    assert calls == [("PATCH", "/api/config-profiles")]


# A lost PATCH response is reconciled as committed when GET shows the requested config.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote, fail_after_apply=True)
    _warp_update(local_cfg, remote, api, lambda panel, uuid: _warp_deepcopy(remote))
    assert remote["uuid"] in wm.read_json(wm.paths(local_cfg)["managed"], {})
    assert calls == [("PATCH", "/api/config-profiles")]


# If read-back is unavailable, preserve the journal; later GET commits locally
# without replaying the remote PATCH.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote)
    reads = {"count": 0}
    def transient_read(panel, uuid):
        reads["count"] += 1
        if reads["count"] <= 2:  # initial snapshot and pre-write recheck
            return _warp_deepcopy(remote)
        raise wm.WarpError("simulated GET timeout")
    try:
        _warp_update(local_cfg, remote, api, transient_read)
    except wm.WarpError as exc:
        assert "journal was preserved" in str(exc)
    else:
        raise AssertionError("unavailable read-back was reported as success")
    journal, _ = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert journal.exists()
    assert remote["uuid"] not in wm.read_json(wm.paths(local_cfg)["managed"], {})
    with patch.object(wm, "get_profile", side_effect=lambda panel, uuid: _warp_deepcopy(remote)):
        assert wm.recover_profile_transaction({"url": "fixture"}, remote["uuid"], local_cfg) == "COMMITTED"
    assert not journal.exists()
    assert remote["uuid"] in wm.read_json(wm.paths(local_cfg)["managed"], {})
    assert calls == [("PATCH", "/api/config-profiles")]


# A local managed-state write failure after confirmed remote mutation is recoverable.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote)
    real_save_json = wm.save_json
    managed_path = wm.paths(local_cfg)["managed"]
    def fail_managed_commit(path, value):
        if Path(path) == managed_path:
            raise OSError("simulated disk full")
        return real_save_json(path, value)
    with patch.object(wm, "require_xray"), \
         patch.object(wm, "confirm_single_node_scope"), \
         patch.object(wm, "backup_profile"), \
         patch.object(wm, "panel_call", side_effect=api), \
         patch.object(wm, "get_profile", side_effect=lambda panel, uuid: _warp_deepcopy(remote)), \
         patch.object(wm, "save_json", side_effect=fail_managed_commit):
        try:
            wm.update_profile(
                {"url": "fixture"}, remote["uuid"],
                {"privateKey": "PRIVATE", "publicKey": "PUBLIC",
                 "address": ["172.16.0.2/32"], "endpoint": "162.159.198.2"},
                local_cfg, "none", []
            )
        except wm.WarpError as exc:
            assert "transaction journal was preserved" in str(exc)
        else:
            raise AssertionError("managed-state persistence failure was swallowed")
    journal, _ = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert journal.exists()
    with patch.object(wm, "get_profile", side_effect=lambda panel, uuid: _warp_deepcopy(remote)):
        assert wm.recover_profile_transaction({"url": "fixture"}, remote["uuid"], local_cfg) == "COMMITTED"
    assert not journal.exists()
    assert remote["uuid"] in wm.read_json(managed_path, {})
    assert calls == [("PATCH", "/api/config-profiles")]


# Rejected PATCH plus read-back of the original config aborts without orphaned state.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    def reject_patch(panel, method, path, body=None):
        if method == "PATCH":
            raise wm.WarpError("simulated HTTP 400")
        return {"ok": True}
    try:
        _warp_update(local_cfg, remote, reject_patch, lambda panel, uuid: _warp_deepcopy(remote))
    except wm.WarpError as exc:
        assert "no remote change was committed" in str(exc)
    else:
        raise AssertionError("rejected Panel mutation was reported as success")
    journal, _ = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert not journal.exists()
    assert not wm.paths(local_cfg)["managed"].exists()


# Third-party remote drift is preserved; no blind compensating PATCH is sent.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    api, calls = _warp_fake_api(remote)
    reads = {"count": 0}
    def third_party_read(panel, uuid):
        reads["count"] += 1
        if reads["count"] <= 2:  # initial snapshot and pre-write recheck
            return _warp_deepcopy(remote)
        result = _warp_deepcopy(remote)
        result["config"]["thirdPartyChange"] = True
        return result
    try:
        _warp_update(local_cfg, remote, api, third_party_read)
    except wm.WarpError as exc:
        assert "no compensating PATCH was sent" in str(exc)
    else:
        raise AssertionError("third-party remote state was overwritten")
    journal, _ = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert journal.exists()
    with patch.object(wm, "get_profile", side_effect=third_party_read):
        try:
            wm.recover_profile_transaction({"url": "fixture"}, remote["uuid"], local_cfg)
        except wm.WarpError as exc:
            assert "no PATCH was sent" in str(exc)
        else:
            raise AssertionError("ambiguous pending transaction was silently discarded")
    assert calls == [("PATCH", "/api/config-profiles")]


# Disable follows the same journalled lifecycle and removes only its owned record.
with tempfile.TemporaryDirectory() as temp:
    local_cfg = dict(wm.DEFAULTS)
    local_cfg["WARP_MASQUE_STATE_DIR"] = str(Path(temp) / "state")
    local_cfg["WARP_MASQUE_BACKUP_DIR"] = str(Path(temp) / "backup")
    remote = _warp_transaction_fixture(local_cfg)
    outbound = wm.build_outbound(
        {"privateKey": "PRIVATE", "publicKey": "PUBLIC",
         "address": ["172.16.0.2/32"], "endpoint": "162.159.198.2"},
        local_cfg, "h2"
    )
    route = wm.build_rule("all", local_cfg["WARP_MASQUE_TAG"])
    remote["config"]["outbounds"].append(outbound)
    remote["config"]["routing"]["rules"].append(route)
    wm.save_json(wm.paths(local_cfg)["managed"], {
        remote["uuid"]: {
            "profileName": "Transaction fixture", "outbound": outbound,
            "rule": route, "transport": "h2", "routeMode": "all", "domains": []
        }
    })
    api, calls = _warp_fake_api(remote)
    with patch.object(wm, "confirm_single_node_scope"), \
         patch.object(wm, "backup_profile"), \
         patch.object(wm, "panel_call", side_effect=api), \
         patch.object(wm, "get_profile", side_effect=lambda panel, uuid: _warp_deepcopy(remote)):
        wm.disable_profile({"url": "fixture"}, remote["uuid"], local_cfg)
    assert not remote["config"]["outbounds"]
    assert not remote["config"]["routing"]["rules"]
    assert remote["uuid"] not in wm.read_json(wm.paths(local_cfg)["managed"], {})
    journal, _ = wm._profile_transaction_paths(local_cfg, remote["uuid"])
    assert not journal.exists()
    assert calls == [("PATCH", "/api/config-profiles")]
