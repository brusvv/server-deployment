#!/usr/bin/env python3
"""Unit tests for the shared Remnawave Panel API token manager."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

_original_language = os.environ.get("SD_LANGUAGE")
os.environ["SD_LANGUAGE"] = "en"

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "remnawave_api", ROOT / "lib" / "remnawave_api.py"
)
api = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = api
SPEC.loader.exec_module(api)

ADMIN_JWT = "eyJhbGciOiJub25lIn0.eyJyb2xlIjoiQURNSU4ifQ.sig"
USER_JWT = "eyJhbGciOiJub25lIn0.eyJyb2xlIjoiVVNFUiJ9.sig"
API_URL = "http://127.0.0.1:3000"
REMOTE_API_URL = "https://panel.example.com"
TOKEN_UUID = "550e8400-e29b-41d4-a716-446655440000"
SCOPE_CATALOG = {
    "response": {
        "wildcard": "*",
        "resources": [{
            "resource": "config-profiles",
            "resourceScopes": ["config-profiles:*", "config-profiles:read", "config-profiles:write"],
            "endpoints": [
                {"key": "config-profiles:list", "kind": "read", "method": "GET", "path": "/config-profiles", "description": "List profiles"},
                {"key": "config-profiles:get", "kind": "read", "method": "GET", "path": "/config-profiles/{uuid}", "description": "Get profile"},
                {"key": "config-profiles:update", "kind": "write", "method": "PATCH", "path": "/config-profiles", "description": "Update profile"},
            ],
        }, {
            "resource": "subscription-template",
            "resourceScopes": ["subscription-template:*", "subscription-template:read", "subscription-template:write"],
            "endpoints": [
                {"key": "subscription-template:list", "kind": "read", "method": "GET", "path": "/subscription-templates", "description": "List subscription templates"},
                {"key": "subscription-template:get", "kind": "read", "method": "GET", "path": "/subscription-templates/{uuid}", "description": "Get subscription template"},
                {"key": "subscription-template:update", "kind": "write", "method": "PATCH", "path": "/subscription-templates", "description": "Update subscription template"},
            ],
        }, {
            "resource": "hosts",
            "resourceScopes": ["hosts:*", "hosts:read", "hosts:write"],
            "endpoints": [
                {"key": "hosts:list", "kind": "read", "method": "GET", "path": "/hosts", "description": "List hosts"},
                {"key": "hosts:update", "kind": "write", "method": "PATCH", "path": "/hosts", "description": "Update host"},
            ],
        }, {
            "resource": "nodes",
            "resourceScopes": ["nodes:*", "nodes:read", "nodes:write"],
            "endpoints": [
                {"key": "nodes:list", "kind": "read", "method": "GET", "path": "/nodes", "description": "List nodes"},
            ],
        }, {
            "resource": "subscription-settings",
            "resourceScopes": ["subscription-settings:*", "subscription-settings:read", "subscription-settings:write"],
            "endpoints": [
                {"key": "subscription-settings:get", "kind": "read", "method": "GET", "path": "/subscription-settings", "description": "Get Subscription Settings"},
                {"key": "subscription-settings:update", "kind": "write", "method": "PATCH", "path": "/subscription-settings", "description": "Update Subscription Settings"},
            ],
        }]
    }
}
EXPECTED_SCOPES = ["config-profiles:list", "config-profiles:get", "config-profiles:update"]
TEMPLATE_SCOPES = ["subscription-template:list", "subscription-template:get", "subscription-template:update"]
HOST_INSPECTOR_SCOPES = ["hosts:list"]
HOST_MANAGER_SCOPES = ["hosts:list", "hosts:update"]
SUBSCRIPTION_SETTINGS_SCOPES = ["subscription-settings:get", "subscription-settings:update"]


# Invalid success bodies report the endpoint and content metadata,
# never the response body (which may contain the one-time token).
class _InvalidJsonResponse:
    status = 200
    headers = {"Content-Type": "text/html; charset=utf-8"}

    def __init__(self, body, final_url):
        self.body = body
        self.final_url = final_url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body

    def geturl(self):
        return self.final_url


with patch.object(
    api.urllib.request,
    "urlopen",
    return_value=_InvalidJsonResponse(
        b"<html>secret-one-time-token</html>",
        API_URL + "/api/tokens",
    ),
):
    try:
        api.http_json(
            API_URL + "/api/tokens", "POST", api.api_headers(API_URL),
            {"name": "legacy-route-inspector"},
        )
    except api.RemnawaveAPIError as exc:
        error = str(exc)
        assert "POST /api/tokens" in error
        assert "HTTP 200" in error
        assert "text/html" in error
        assert "final path: /api/tokens" in error
        assert "may have reached the Panel" in error
        assert "secret-one-time-token" not in error
    else:
        raise AssertionError("an HTML response was accepted as API JSON")

# URL and proxy-header rules are shared by every Remnawave integration.
assert api.normalize_api_url(API_URL) == (API_URL, True)
assert api.normalize_api_url("http://localhost:3000")[1] is True
assert api.normalize_api_url("http://[::1]:3000")[1] is True
assert api.normalize_api_url("https://panel.example.com")[1] is False
for invalid in (
    "http://panel.example.com",
    "ftp://127.0.0.1:3000",
    "https://user:pass@panel.example.com",
    "https://panel.example.com/path",
    "https://panel.example.com/?token=secret",
    "http://localhost.evil.example:3000",
):
    try:
        api.normalize_api_url(invalid)
    except api.RemnawaveAPIError:
        pass
    else:
        raise AssertionError(f"unsafe API URL accepted: {invalid}")

local_headers = api.api_headers(API_URL, "secret-token")
assert local_headers["Authorization"] == "Bearer secret-token"
assert local_headers["X-Forwarded-For"] == "127.0.0.1"
assert local_headers["X-Forwarded-Proto"] == "https"
assert local_headers["X-Remnawave-Client-Type"] == "browser"
remote_headers = api.api_headers("https://panel.example.com", "secret-token")
assert remote_headers["Authorization"] == "Bearer secret-token"
assert "X-Forwarded-For" not in remote_headers
assert "X-Forwarded-Proto" not in remote_headers
assert "X-Remnawave-Client-Type" not in remote_headers
remote_admin_headers = api.admin_api_headers(REMOTE_API_URL, ADMIN_JWT)
assert remote_admin_headers["Authorization"] == "Bearer " + ADMIN_JWT
assert remote_admin_headers["X-Remnawave-Client-Type"] == "browser"
assert "X-Forwarded-For" not in remote_admin_headers
assert "X-Forwarded-Proto" not in remote_admin_headers
assert api.jwt_role(ADMIN_JWT) == "ADMIN"
assert api.jwt_role(USER_JWT) == "USER"
assert api.jwt_role("not-a-jwt") is None


def fake_responses(calls):
    def request(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "new-shared-token"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": [{"uuid": "profile-1"}]}}
        if url.endswith("/api/subscription-templates"):
            return {"response": {"templates": [{"uuid": "template-1"}]}}
        if url.endswith("/api/hosts"):
            return {"response": []}
        if url.endswith("/api/subscription-settings"):
            return {"response": {"uuid": TOKEN_UUID, "responseRules": {"version": "1", "rules": []}, "hwidSettings": {"enabled": False, "fallbackDeviceLimit": 3}, "serveJsonAtBaseSubscription": False}}
        if url.endswith("/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/users"):
            return {"response": {"users": []}}
        raise AssertionError((url, method))
    return request


# HTTP 400 diagnostics expose only safe, typed fields from the Panel response.
validation_error = {
    "message": "Bad Request Exception",
    "statusCode": 400,
    "errors": [{
        "validation": "isEnum",
        "code": "invalid_enum_value",
        "message": "token=do-not-print-this",
        "path": ["scopes"],
    }],
}
detail = api._panel_http_error_detail(json.dumps(validation_error).encode("utf-8"))
assert "Bad Request Exception" in detail
assert "scopes (isEnum)" in detail
assert "do-not-print-this" not in detail
business_error = {
    "message": "Rejected Bearer top.secret.value; password=hunter2",
    "errorCode": "API_TOKEN_REJECTED",
}
detail = api._panel_http_error_detail(json.dumps(business_error).encode("utf-8"))
assert "API_TOKEN_REJECTED" in detail
assert "Bearer [redacted]" in detail
assert "hunter2" not in detail
assert "top.secret.value" not in detail
assert api._panel_http_error_detail(b"<html>proxy error</html>") == ""

# Scope resolution uses the exact endpoint catalog and refuses wildcard fallback.
assert api.resolve_token_scopes(SCOPE_CATALOG) == EXPECTED_SCOPES
assert api.resolve_token_scopes(
    SCOPE_CATALOG, consumers=("subscription-templates",)
) == TEMPLATE_SCOPES
assert api.resolve_token_scopes(
    SCOPE_CATALOG, consumers=("client-host-manager",)
) == HOST_MANAGER_SCOPES
assert api.resolve_token_scopes(
    SCOPE_CATALOG, consumers=("subscription-settings",)
) == SUBSCRIPTION_SETTINGS_SCOPES
assert api.resolve_token_scopes(
    SCOPE_CATALOG, consumers=("config-profiles", "subscription-templates")
) == EXPECTED_SCOPES + TEMPLATE_SCOPES
try:
    api.resolve_token_scopes({"wildcard": "*", "resources": [{"resource": "config-profiles", "endpoints": []}]})
except api.RemnawaveAPIError as exc:
    assert "refusing" in str(exc)
else:
    raise AssertionError("missing fine-grained scopes accepted")
try:
    api.resolve_token_scopes({"resources": SCOPE_CATALOG["response"]["resources"]})
except api.RemnawaveAPIError as exc:
    assert "catalog" in str(exc)
else:
    raise AssertionError("scope catalog without wildcard contract accepted")
duplicate_catalog = json.loads(json.dumps(SCOPE_CATALOG))
duplicate_catalog["response"]["resources"].append(duplicate_catalog["response"]["resources"][0])
try:
    api.resolve_token_scopes(duplicate_catalog)
except api.RemnawaveAPIError as exc:
    assert "uniquely" in str(exc)
else:
    raise AssertionError("duplicate Config Profiles resource groups accepted")
broad_catalog = json.loads(json.dumps(SCOPE_CATALOG))
broad_catalog["response"]["resources"][0]["endpoints"][0]["key"] = "config-profiles:read"
try:
    api.resolve_token_scopes(broad_catalog)
except api.RemnawaveAPIError as exc:
    assert "config-profiles:list" in str(exc)
else:
    raise AssertionError("resource-wide read scope accepted in place of fine-grained list scope")


# A new token is created only after administrator login and is not saved until
# the newly issued token can successfully read Config Profiles.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "remnawave" / "api.json"
    calls = []
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        saved = api.configure_api(
            API_URL,
            state,
            http_json_fn=fake_responses(calls),
            input_fn=lambda prompt: "admin",
            password_fn=lambda prompt: "admin-password",
        )
    assert saved == {
        "url": API_URL,
        "token": "new-shared-token",
        "tokenSource": "server-deployment",
        "tokenUuid": TOKEN_UUID,
        "scopes": EXPECTED_SCOPES,
        "consumers": ["config-profiles"],
    }
    assert calls[0][0].endswith("/api/auth/login")
    assert calls[0][1] == "POST"
    scope_request = next(call for call in calls if call[0].endswith("/api/tokens/scopes"))
    assert scope_request[1] == "GET"
    assert scope_request[2]["Authorization"] == "Bearer " + ADMIN_JWT
    assert scope_request[2]["X-Remnawave-Client-Type"] == "browser"
    mint = next(call for call in calls if call[0].endswith("/api/tokens"))
    assert mint[1] == "POST"
    assert mint[3] == {
        "name": "server-deployment",
        "expiresInDays": 365,
        "scopes": EXPECTED_SCOPES,
    }
    assert mint[2]["Authorization"] == "Bearer " + ADMIN_JWT
    assert calls[-1][0].endswith("/api/config-profiles")
    assert json.loads(state.read_text(encoding="utf-8")) == saved
    assert os.stat(state).st_mode & 0o777 == 0o600
    assert os.stat(state.parent).st_mode & 0o777 == 0o700
    assert "new-shared-token" not in output.getvalue()
    assert all(scope in output.getvalue() for scope in EXPECTED_SCOPES)
    assert "365 days" in output.getvalue()

    # A still-valid token is reused: no admin login and no token mint.
    calls.clear()
    reused = api.configure_api(
        API_URL, state, http_json_fn=fake_responses(calls)
    )
    assert reused == saved
    assert len(calls) == 1
    assert calls[0][0].endswith("/api/config-profiles")


# A separate Client Whitelist credential receives only exact Subscription Template
# list/get/update permissions; it does not inherit Config Profile or wildcard scopes.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "remnawave" / "client-whitelist-api.json"
    calls = []
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        saved = api.configure_api(
            API_URL,
            state,
            consumers=("subscription-templates",),
            token_name="legacy-client-whitelist",
            http_json_fn=fake_responses(calls),
            input_fn=lambda prompt: "admin",
            password_fn=lambda prompt: "admin-password",
        )
    assert saved["consumers"] == ["subscription-templates"]
    assert saved["scopes"] == TEMPLATE_SCOPES
    assert saved["tokenUuid"] == TOKEN_UUID
    mint = next(call for call in calls if call[0].endswith("/api/tokens"))
    assert mint[3] == {
        "name": "legacy-client-whitelist",
        "expiresInDays": 365,
        "scopes": TEMPLATE_SCOPES,
    }
    assert len(mint[3]["name"]) <= 32
    assert calls[-1][0].endswith("/api/subscription-templates")
    assert "config-profiles:list" not in mint[3]["scopes"]
    assert "*" not in mint[3]["scopes"]
    assert api.get_managed_config(
        state, consumers=("subscription-templates",),
        api_call_fn=lambda panel, method, path, body=None: {"templates": []},
    ) == saved
    # The same token cannot be repurposed as a Config Profiles token.
    try:
        api.get_managed_config(
            state, consumers=("config-profiles",),
            api_call_fn=lambda panel, method, path, body=None: {"configProfiles": []},
        )
    except api.RemnawaveAPIError as exc:
        assert "not authorized" in str(exc)
    else:
        raise AssertionError("template-only API token was accepted for Config Profiles")

    # The token store is not trusted as a scope source if the persisted scope
    # list has been broadened or the exact granular metadata is missing.
    api.save_config({**saved, "scopes": TEMPLATE_SCOPES + ["*"]}, state)
    try:
        api.get_managed_config(
            state, consumers=("subscription-templates",),
            api_call_fn=lambda panel, method, path, body=None: {"templates": []},
        )
    except api.RemnawaveAPIError as exc:
        assert "exactly match" in str(exc)
    else:
        raise AssertionError("broadened template token scopes were accepted")

    api.save_config(
        {key: value for key, value in saved.items() if key != "scopes"},
        state,
    )
    try:
        api.get_managed_config(
            state, consumers=("subscription-templates",),
            api_call_fn=lambda panel, method, path, body=None: {"templates": []},
        )
    except api.RemnawaveAPIError as exc:
        assert "exactly match" in str(exc)
    else:
        raise AssertionError("template token without stored exact scopes was accepted")


# Subscription Settings gets its own GET/PATCH-only token, separate from template write access.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "remnawave" / "subscription-settings-api.json"
    calls = []
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        saved = api.configure_api(
            API_URL,
            state,
            consumers=("subscription-settings",),
            token_name="legacy-subscription-settings",
            http_json_fn=fake_responses(calls),
            input_fn=lambda prompt: "admin",
            password_fn=lambda prompt: "admin-password",
        )
    assert saved["consumers"] == ["subscription-settings"]
    assert saved["scopes"] == SUBSCRIPTION_SETTINGS_SCOPES
    assert saved["tokenUuid"] == TOKEN_UUID
    mint = next(call for call in calls if call[0].endswith("/api/tokens"))
    assert mint[3] == {
        "name": "legacy-subscription-settings",
        "expiresInDays": 365,
        "scopes": SUBSCRIPTION_SETTINGS_SCOPES,
    }
    assert calls[-1][0].endswith("/api/subscription-settings")
    assert "*" not in mint[3]["scopes"]
    assert "subscription-template:update" not in mint[3]["scopes"]
    assert "config-profiles:update" not in mint[3]["scopes"]
    api._assert_token_consumers(saved, ("subscription-settings",))
    try:
        api._assert_token_consumers(saved, ("subscription-templates",))
    except api.RemnawaveAPIError as exc:
        assert "not authorized" in str(exc)
    else:
        raise AssertionError("Subscription Settings token was reused as a template token")

# A newly minted token is revoked with the admin JWT when validation fails.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    calls = []

    def validation_failure(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "orphan-candidate"}}
        if url.endswith("/api/config-profiles"):
            raise api.RemnawaveAPIError("profile endpoint unavailable")
        if url.endswith("/api/tokens/" + TOKEN_UUID) and method == "DELETE":
            return {}
        raise AssertionError((url, method))

    try:
        api.configure_api(REMOTE_API_URL, state, http_json_fn=validation_failure,
                          input_fn=lambda prompt: "admin",
                          password_fn=lambda prompt: "password")
    except api.RemnawaveAPIError as exc:
        assert "profile endpoint unavailable" in str(exc)
    else:
        raise AssertionError("validation failure was swallowed")
    mint = next(item for item in calls if item[0].endswith("/api/tokens") and item[1] == "POST")
    assert mint[2]["X-Remnawave-Client-Type"] == "browser"
    assert "X-Forwarded-For" not in mint[2]
    deletion = next(item for item in calls if item[1] == "DELETE")
    assert deletion[0].endswith("/api/tokens/" + TOKEN_UUID)
    assert deletion[2]["Authorization"] == "Bearer " + ADMIN_JWT
    assert deletion[2]["X-Remnawave-Client-Type"] == "browser"
    assert "X-Forwarded-For" not in deletion[2]
    assert not state.exists(), "failed setup left a local token file"



# A local persistence failure also triggers remote token revocation.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    calls = []

    def successful_api(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "not-persisted"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        if url.endswith("/api/tokens/" + TOKEN_UUID) and method == "DELETE":
            return {}
        raise AssertionError((url, method))

    with patch.object(api, "save_config", side_effect=OSError("disk full")):
        try:
            api.configure_api(API_URL, state, http_json_fn=successful_api,
                              input_fn=lambda prompt: "admin",
                              password_fn=lambda prompt: "password")
        except api.RemnawaveAPIError as exc:
            assert "disk full" in str(exc)
        else:
            raise AssertionError("persistence failure was swallowed")
    deletion = next(item for item in calls if item[1] == "DELETE")
    assert deletion[2]["Authorization"] == "Bearer " + ADMIN_JWT
    assert not state.exists()

# Failed cleanup is reported without replacing the original setup error or
# printing the one-time token secret.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    calls = []

    def failed_cleanup(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "orphan-candidate"}}
        if url.endswith("/api/config-profiles"):
            raise api.RemnawaveAPIError("validation failed")
        if url.endswith("/api/tokens/" + TOKEN_UUID) and method == "DELETE":
            raise api.RemnawaveAPIError("delete forbidden")
        raise AssertionError((url, method))

    errors = io.StringIO()
    with contextlib.redirect_stderr(errors):
        try:
            api.configure_api(API_URL, state, http_json_fn=failed_cleanup,
                              input_fn=lambda prompt: "admin",
                              password_fn=lambda prompt: "password")
        except api.RemnawaveAPIError as exc:
            assert "validation failed" in str(exc)
        else:
            raise AssertionError("validation failure was swallowed")
    assert TOKEN_UUID in errors.getvalue()
    assert "may still be active" in errors.getvalue()
    assert "orphan-candidate" not in errors.getvalue()



# Shared-token rotation restores the exact old state when directory fsync
# fails after atomic publication. The old token is not revoked, and unrelated
# state metadata survives a successful replacement.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "remnawave" / "api.json"
    old_scopes = [
        "config-profiles:list", "config-profiles:get", "config-profiles:update",
        "subscription-template:list", "subscription-template:get", "subscription-template:update",
        "hosts:list", "subscription-settings:get", "subscription-settings:update",
        "nodes:list",
    ]
    old_state = {
        "url": API_URL,
        "token": "old-shared-token",
        "tokenSource": "server-deployment",
        "tokenUuid": "550e8400-e29b-41d4-a716-446655440099",
        "scopes": old_scopes,
        "consumers": [
            "config-profiles", "subscription-templates", "client-host-inspector",
            "subscription-settings", "route-inspector",
        ],
        "operatorMetadata": {"owner": "operator", "revision": 7},
    }
    api.save_config(old_state, state)
    original_bytes = state.read_bytes()
    new_uuid = "550e8400-e29b-41d4-a716-446655440098"
    calls = []

    def rotation_http(url, method, headers, body=None):
        calls.append((url, method, body))
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens") and method == "POST":
            assert body["scopes"] == [
                "config-profiles:list", "config-profiles:get", "config-profiles:update",
                "subscription-template:list", "subscription-template:get", "subscription-template:update",
                "hosts:list", "hosts:update",
                "subscription-settings:get", "subscription-settings:update", "nodes:list",
            ]
            assert "*" not in body["scopes"]
            return {"response": {"uuid": new_uuid, "token": "new-shared-token"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        if url.endswith("/api/subscription-templates"):
            return {"response": {"templates": []}}
        if url.endswith("/api/hosts"):
            return {"response": []}
        if url.endswith("/api/subscription-settings"):
            return {"response": {"uuid": TOKEN_UUID, "responseRules": {"rules": []}}}
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/api/tokens/" + new_uuid) and method == "DELETE":
            return {"response": {"isDeleted": True}}
        raise AssertionError((url, method, body))

    real_replace = api.durable_fs.replace_bytes
    fail_after_publish = {"pending": True}

    def replace_then_fail_once(path, data, **kwargs):
        real_replace(path, data, **kwargs)
        if Path(path) == state and fail_after_publish["pending"]:
            fail_after_publish["pending"] = False
            raise OSError("injected parent-directory fsync failure")

    with patch.object(api.durable_fs, "replace_bytes", side_effect=replace_then_fail_once):
        try:
            api.configure_shared_api(
                url=API_URL,
                state_file=state,
                admin_access_token=ADMIN_JWT,
                http_json_fn=rotation_http,
            )
        except api.RemnawaveAPIError as exc:
            assert "fsync failure" in str(exc)
        else:
            raise AssertionError("post-publication fsync failure was swallowed")

    assert state.read_bytes() == original_bytes
    assert api.read_config(state) == old_state
    assert os.stat(state).st_mode & 0o777 == 0o600
    assert os.stat(state.parent).st_mode & 0o777 == 0o700
    deleted = [url for url, method, _ in calls if method == "DELETE"]
    assert deleted == [API_URL + "/api/tokens/" + new_uuid]
    assert "new-shared-token" not in state.read_text(encoding="utf-8")

# A successful shared-token rotation preserves unrelated operator metadata.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    old_state = {
        "url": API_URL, "token": "old-token", "tokenSource": "server-deployment",
        "tokenUuid": "550e8400-e29b-41d4-a716-446655440097",
        "scopes": old_scopes,
        "consumers": [
            "config-profiles", "subscription-templates", "client-host-inspector",
            "subscription-settings", "route-inspector",
        ],
        "operatorMetadata": {"ticket": "OPS-42"},
    }
    api.save_config(old_state, state)
    new_uuid = "550e8400-e29b-41d4-a716-446655440096"
    calls = []

    def successful_rotation_http(url, method, headers, body=None):
        calls.append((url, method, body))
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens") and method == "POST":
            return {"response": {"uuid": new_uuid, "token": "rotated-token"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        if url.endswith("/api/subscription-templates"):
            return {"response": {"templates": []}}
        if url.endswith("/api/hosts"):
            return {"response": []}
        if url.endswith("/api/subscription-settings"):
            return {"response": {"uuid": TOKEN_UUID, "responseRules": {"rules": []}}}
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/api/tokens/" + old_state["tokenUuid"]) and method == "DELETE":
            return {"response": {"isDeleted": True}}
        raise AssertionError((url, method, body))

    rotated = api.configure_shared_api(
        url=API_URL,
        state_file=state,
        admin_access_token=ADMIN_JWT,
        http_json_fn=successful_rotation_http,
    )
    assert rotated["tokenUuid"] == new_uuid
    assert rotated["operatorMetadata"] == {"ticket": "OPS-42"}
    assert api.read_config(state)["operatorMetadata"] == {"ticket": "OPS-42"}
    assert api.read_config(state)["consumers"] == list(api.SHARED_TOKEN_CONSUMERS)
    assert "hosts:update" in api.read_config(state)["scopes"]
    assert "rotated-token" not in state.read_text(encoding="utf-8")

# An explicit 401/403 permits re-authentication; a transient failure does not.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    api.save_config(
        {"url": API_URL, "token": "expired-token", "tokenSource": "server-deployment"},
        state,
    )
    calls = []

    def auth_then_reissue(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/config-profiles") and len(calls) == 1:
            raise api.RemnawaveAuthError("HTTP 401")
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "replacement-token"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        raise AssertionError((url, method))

    def confirm_expired_token(prompt):
        lowered = prompt.lower()
        if "replace" in lowered or "замен" in lowered:
            return "y"
        return "admin"

    class _TestTTY(io.StringIO):
        def isatty(self):
            return True

    with patch.object(api.sys, "stdin", _TestTTY()), patch.object(api.sys, "stdout", _TestTTY()):
        replacement = api.configure_api(
            API_URL,
            state,
            http_json_fn=auth_then_reissue,
            input_fn=confirm_expired_token,
            password_fn=lambda prompt: "password",
        )
    assert replacement["token"] == "replacement-token"
    assert any(item[0].endswith("/api/auth/login") for item in calls)

    calls.clear()

    def temporary_failure(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        raise api.RemnawaveAPIError("connection timeout")

    try:
        api.configure_api(API_URL, state, http_json_fn=temporary_failure)
    except api.RemnawaveAPIError as exc:
        assert "timeout" in str(exc)
    else:
        raise AssertionError("transient API failure was swallowed")
    assert not any(item[0].endswith("/api/auth/login") for item in calls)


# Only project-managed legacy WARP credentials can be migrated to shared state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    shared = root / "remnawave" / "api.json"
    legacy = root / "warp-masque" / "panel-api.json"
    legacy.parent.mkdir(mode=0o700)
    legacy_config = {
        "url": API_URL,
        "token": "legacy-managed-token",
        "tokenSource": "server-deployment",
    }
    api.save_config(legacy_config, legacy)
    validated = api.get_managed_config(
        shared,
        legacy_paths=[legacy],
        api_call_fn=lambda panel, method, path, body=None: {"configProfiles": []},
    )
    assert validated == legacy_config
    assert json.loads(shared.read_text(encoding="utf-8")) == legacy_config
    assert not legacy.exists()

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    shared = root / "remnawave" / "api.json"
    manual = root / "warp-masque" / "panel-api.json"
    manual.parent.mkdir(mode=0o700)
    api.save_config({"url": API_URL, "token": "manual-token"}, manual)
    assert api.get_managed_config(shared, legacy_paths=[manual]) is None
    assert not shared.exists()
    assert manual.exists()


# A malformed terminal input must safely skip optional first-run setup.
class _TestTTY(io.StringIO):
    def isatty(self):
        return True

with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    captured = _TestTTY()
    malformed_input = UnicodeDecodeError("utf-8", b"\xd0", 0, 1, "invalid continuation byte")
    with patch.object(api.sys, "stdin", _TestTTY("")), \
         patch.object(api.sys, "stdout", captured), \
         patch("builtins.input", side_effect=malformed_input):
        result = api.initial_setup(state)
    assert result == 10
    assert "could not be decoded" in captured.getvalue()
    assert not state.exists()

# A manually managed canonical credential file is never silently overwritten.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    manual = {"url": API_URL, "token": "operator-managed-token"}
    api.save_config(manual, state)
    calls = []
    try:
        api.configure_api(
            API_URL,
            state,
            http_json_fn=lambda *args: calls.append(args),
            input_fn=lambda prompt: "must-not-be-called",
            password_fn=lambda prompt: "must-not-be-called",
        )
    except api.RemnawaveAPIError as exc:
        assert "unmanaged credentials" in str(exc)
    else:
        raise AssertionError("unmanaged canonical credentials were overwritten")
    assert json.loads(state.read_text(encoding="utf-8")) == manual
    assert calls == []

# A manual canonical store also blocks migration from an old managed WARP file.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    shared = root / "remnawave" / "api.json"
    legacy = root / "warp-masque" / "panel-api.json"
    legacy.parent.mkdir(mode=0o700)
    manual = {"url": API_URL, "token": "operator-managed-token"}
    api.save_config(manual, shared)
    api.save_config(
        {"url": API_URL, "token": "legacy-managed-token", "tokenSource": "server-deployment"},
        legacy,
    )
    try:
        api.get_managed_config(
            shared,
            legacy_paths=[legacy],
            api_call_fn=lambda panel, method, path, body=None: {"configProfiles": []},
        )
    except api.RemnawaveAPIError as exc:
        assert "unmanaged credentials" in str(exc)
    else:
        raise AssertionError("legacy migration overwrote canonical operator credentials")
    assert json.loads(shared.read_text(encoding="utf-8")) == manual
    assert legacy.exists()

# Unsafe permissions and symlinked state files are rejected.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    state.write_text(json.dumps({"token": "not-safe"}), encoding="utf-8")
    os.chmod(state, 0o644)
    try:
        api.read_config(state)
    except api.RemnawaveAPIError as exc:
        assert "0600" in str(exc)
    else:
        raise AssertionError("group-readable API state accepted")

    link = Path(temp) / "api-link.json"
    link.symlink_to(state)
    try:
        api.read_config(link)
    except api.RemnawaveAPIError:
        pass
    else:
        raise AssertionError("symlinked API state accepted")


# Headless installation safely skips optional API setup.
not_tty_in = io.StringIO()
not_tty_out = io.StringIO()
with patch.object(api.sys, "stdin", not_tty_in), patch.object(api.sys, "stdout", not_tty_out):
    assert api.initial_setup(Path("/tmp/unused-remnawave-api.json")) == 10


# Existing malformed or scope-inconsistent token state must preserve its
# primary diagnostic and must not be reinterpreted as an absent token.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    malformed = b'{"tokenSource":"server-deployment","token":'
    state.write_bytes(malformed)
    os.chmod(state, 0o600)
    try:
        api.initial_setup(state)
    except api.RemnawaveAPIError as exc:
        assert "Cannot read Remnawave API state" in str(exc)
    else:
        raise AssertionError("initial setup swallowed a corrupt shared-token state")
    assert state.read_bytes() == malformed

with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    invalid_shared = {
        "url": API_URL,
        "token": "preserve-this-token",
        "tokenSource": "server-deployment",
        "consumers": list(api.SHARED_TOKEN_CONSUMERS),
        "scopes": ["config-profiles:list"],
    }
    api.save_config(invalid_shared, state)
    original = state.read_bytes()
    try:
        api.initial_setup(state)
    except api.RemnawaveAPIError as exc:
        assert "scopes" in str(exc)
    else:
        raise AssertionError("initial setup replaced a shared token with invalid scopes")
    assert state.read_bytes() == original

with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    legacy_token = {
        "url": API_URL,
        "token": "valid-legacy-config-token",
        "tokenSource": "server-deployment",
        "consumers": ["config-profiles"],
        "scopes": EXPECTED_SCOPES,
    }
    api.save_config(legacy_token, state)
    original = state.read_bytes()
    output = io.StringIO()
    with patch.object(api.sys, "stdin", io.StringIO()), patch.object(api.sys, "stdout", output):
        assert api.initial_setup(state) == 10
    assert state.read_bytes() == original
    assert "explicit confirmation" in output.getvalue()

with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "api.json"
    expired = {
        "url": API_URL,
        "token": "expired-token",
        "tokenSource": "server-deployment",
        "consumers": ["config-profiles"],
        "scopes": EXPECTED_SCOPES,
    }
    api.save_config(expired, state)
    original = state.read_bytes()
    calls = []

    def rejected_without_consent(url, method, headers, body=None):
        calls.append((url, method, body))
        if url.endswith("/api/config-profiles"):
            raise api.RemnawaveAuthError("HTTP 401")
        raise AssertionError((url, method))

    class _TestTTY(io.StringIO):
        def isatty(self):
            return True

    with patch.object(api.sys, "stdin", _TestTTY()), patch.object(api.sys, "stdout", _TestTTY()):
        try:
            api.configure_api(
                API_URL, state, http_json_fn=rejected_without_consent,
                input_fn=lambda _prompt: "n",
            )
        except api.RemnawaveAPIError as exc:
            assert "declined" in str(exc)
        else:
            raise AssertionError("replacement token was minted without consent")
    assert state.read_bytes() == original
    assert not any(url.endswith("/api/tokens") and method == "POST" for url, method, _ in calls)

# Route Inspector requires only Node/Profile list scopes. Profile detail and
# user listing are included only when the Panel advertises their exact GET scopes.
ROUTE_INSPECTOR_SCOPES = [
    "nodes:list",
    "config-profiles:list",
    "config-profiles:get",
    "config-profiles:get-computed",
]
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "route-inspector-api.json"
    calls = []
    output = io.StringIO()

    def route_responses(url, method, headers, body=None):
        calls.append((url, method, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            resources = [
                {"resource": "nodes", "endpoints": [
                    {"method": "GET", "path": "/nodes", "key": "nodes:list"}
                ]},
                {"resource": "config-profiles", "endpoints": [
                    {"method": "GET", "path": "/config-profiles", "key": "config-profiles:list"},
                    {"method": "GET", "path": "/config-profiles/{uuid}", "key": "config-profiles:get"},
                    {"method": "GET", "path": "/config-profiles/{uuid}/computed-config", "key": "config-profiles:get-computed"},
                ]},
            ]
            return {"response": {"wildcard": "*", "resources": resources}}
        if url.endswith("/api/tokens"):
            return {"response": {"uuid": TOKEN_UUID, "token": "route-inspector-token"}}
        if url.endswith("/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        raise AssertionError((url, method))

    with contextlib.redirect_stdout(output):
        saved = api.configure_api(
            API_URL, state, consumers=("route-inspector",),
            token_name="legacy-route-inspector",
            http_json_fn=route_responses,
            input_fn=lambda prompt: "admin",
            password_fn=lambda prompt: "admin-password",
        )
    assert any(url.endswith("/api/nodes") and method == "GET" for url, method, _ in calls)
    token_request = next(item for item in calls if item[0].endswith("/api/tokens"))
    assert token_request[2]["name"] == "legacy-route-inspector"
    assert len(token_request[2]["name"]) <= 32
    assert token_request[2]["scopes"] == ROUTE_INSPECTOR_SCOPES
    assert saved["consumers"] == ["route-inspector"]
    assert not any(item[0].endswith("/users") for item in calls)
    assert "route-inspector-token" not in output.getvalue()

    # The newly stored token can be read again with the same mandatory scopes;
    # optional user/profile-detail scopes do not alter Node/Profile selection.
    reuse_calls = []
    def route_catalog_reads(panel, method, path, body=None):
        reuse_calls.append(path)
        if path == "/api/nodes":
            return {"nodes": []}
        if path == "/api/config-profiles":
            return {"configProfiles": []}
        raise AssertionError(path)
    reused = api.get_managed_config(
        state, consumers=("route-inspector",), api_call_fn=route_catalog_reads
    )
    assert reused == saved
    assert reuse_calls == ["/api/nodes", "/api/config-profiles"]

# User listing is an optional fine-grained permission. If the Panel
# advertises precisely GET /users -> users:list, grant it; if absent, keep the
# required Node/Profile-only scope set.
scope_catalog_with_optional_users = {
    "response": {
        "wildcard": "*",
        "resources": [
            {"resource": "nodes", "endpoints": [
                {"method": "GET", "path": "/nodes", "key": "nodes:list"}
            ]},
            {"resource": "config-profiles", "endpoints": [
                {"method": "GET", "path": "/config-profiles", "key": "config-profiles:list"},
                {"method": "GET", "path": "/config-profiles/{uuid}", "key": "config-profiles:get"},
                {"method": "GET", "path": "/config-profiles/{uuid}/computed-config", "key": "config-profiles:get-computed"},
            ]},
            {"resource": "users", "endpoints": [
                {"method": "GET", "path": "/users", "key": "users:list"}
            ]},
        ],
    }
}
assert api.resolve_token_scopes(
    scope_catalog_with_optional_users, consumers=("route-inspector",)
) == [
    "nodes:list", "config-profiles:list", "config-profiles:get",
    "config-profiles:get-computed", "users:list",
]
scope_catalog_without_users = {
    "response": {
        "wildcard": "*",
        "resources": scope_catalog_with_optional_users["response"]["resources"][:2],
    }
}
assert api.resolve_token_scopes(
    scope_catalog_without_users, consumers=("route-inspector",)
) == [
    "nodes:list", "config-profiles:list",
    "config-profiles:get", "config-profiles:get-computed",
]

# Reconfiguring an existing list-only Route Inspector token asks before
# replacement. Declining preserves the working token without minting anything.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "route-inspector-api.json"
    existing = {
        "url": API_URL,
        "token": "existing-route-token",
        "tokenSource": "server-deployment",
        "tokenUuid": TOKEN_UUID,
        "consumers": ["route-inspector"],
        "scopes": ["nodes:list", "config-profiles:list", "users:list"],
    }
    api.save_config(existing, state)
    calls = []

    def existing_token_reads(url, method, headers, body=None):
        calls.append((url, method, headers.get("Authorization"), body))
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        raise AssertionError((url, method))

    declined = api.configure_api(
        API_URL, state, consumers=("route-inspector",),
        token_name="legacy-route-inspector",
        http_json_fn=existing_token_reads,
        input_fn=lambda prompt: "n",
        password_fn=lambda prompt: "unused",
    )
    assert declined == existing
    assert not any(url.endswith("/api/tokens") for url, *_ in calls)
    assert api.read_config(state) == existing

# Accepting the upgrade mints and validates the expanded read-only token first,
# stores it, then attempts to revoke the previous token.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "route-inspector-api.json"
    existing = {
        "url": API_URL,
        "token": "existing-route-token",
        "tokenSource": "server-deployment",
        "tokenUuid": TOKEN_UUID,
        "consumers": ["route-inspector"],
        "scopes": ["nodes:list", "config-profiles:list", "users:list"],
    }
    api.save_config(existing, state)
    new_uuid = "550e8400-e29b-41d4-a716-446655440001"
    upgrade_calls = []

    def upgraded_responses(url, method, headers, body=None):
        upgrade_calls.append((url, method, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return {"response": {"wildcard": "*", "resources": [
                {"resource": "nodes", "endpoints": [
                    {"method": "GET", "path": "/nodes", "key": "nodes:list"},
                ]},
                {"resource": "config-profiles", "endpoints": [
                    {"method": "GET", "path": "/config-profiles", "key": "config-profiles:list"},
                    {"method": "GET", "path": "/config-profiles/{uuid}", "key": "config-profiles:get"},
                    {"method": "GET", "path": "/config-profiles/{uuid}/computed-config", "key": "config-profiles:get-computed"},
                ]},
                {"resource": "users", "endpoints": [
                    {"method": "GET", "path": "/users", "key": "users:list"},
                ]},
            ]}}
        if url.endswith("/api/tokens") and method == "POST":
            return {"response": {"uuid": new_uuid, "token": "new-route-token"}}
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": []}}
        if url.endswith("/api/tokens/" + TOKEN_UUID) and method == "DELETE":
            return {"response": {"isDeleted": True}}
        raise AssertionError((url, method, body))

    def upgrade_inputs(prompt):
        if "Recreate it" in prompt:
            return "y"
        if "administrator login" in prompt:
            return "admin"
        raise AssertionError(prompt)

    with contextlib.redirect_stdout(io.StringIO()):
        upgraded = api.configure_api(
            API_URL, state, consumers=("route-inspector",),
            token_name="legacy-route-inspector",
            http_json_fn=upgraded_responses,
            input_fn=upgrade_inputs,
            password_fn=lambda prompt: "admin-password",
        )
    assert upgraded["tokenUuid"] == new_uuid
    assert upgraded["scopes"] == [
        "nodes:list", "config-profiles:list", "config-profiles:get",
        "config-profiles:get-computed", "users:list",
    ]
    assert api.read_config(state) == upgraded
    assert any(url.endswith("/api/tokens/" + TOKEN_UUID) and method == "DELETE"
               for url, method, _ in upgrade_calls)

# Previously issued tokens can carry any subset of the advertised optional scopes.
# Arbitrary write scopes are still rejected.
# A token issued before profile-detail support with only the three scopes
# shown in the operator's current token remains usable for list-based selection.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "existing-list-only-route-token.json"
    existing = {
        "url": API_URL,
        "token": "existing-route-token",
        "tokenSource": "server-deployment",
        "tokenUuid": TOKEN_UUID,
        "consumers": ["route-inspector"],
        "scopes": ["nodes:list", "config-profiles:list", "users:list"],
    }
    api.save_config(existing, state)
    calls = []
    def existing_route_api(panel, method, path, body=None):
        calls.append(path)
        if path == "/api/nodes":
            return {"nodes": []}
        if path == "/api/config-profiles":
            return {"configProfiles": []}
        raise AssertionError(path)
    reused_existing = api.get_managed_config(
        state, consumers=("route-inspector",), api_call_fn=existing_route_api
    )
    assert reused_existing == existing
    assert calls == ["/api/nodes", "/api/config-profiles"]

with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "legacy-route-inspector-api.json"
    legacy = {
        "url": API_URL,
        "token": "legacy-route-token",
        "tokenSource": "server-deployment",
        "tokenUuid": TOKEN_UUID,
        "consumers": ["route-inspector"],
        "scopes": [
            "nodes:list",
            "config-profiles:list",
            "config-profiles:get",
            "users:list",
        ],
    }
    api.save_config(legacy, state)
    calls = []
    def legacy_route_api(panel, method, path, body=None):
        calls.append(path)
        if path == "/api/nodes":
            return {"nodes": []}
        if path == "/api/config-profiles":
            return {"configProfiles": []}
        raise AssertionError(path)
    reused_legacy = api.get_managed_config(
        state, consumers=("route-inspector",), api_call_fn=legacy_route_api
    )
    assert reused_legacy == legacy
    assert calls == ["/api/nodes", "/api/config-profiles"]
    api.save_config({**legacy, "scopes": legacy["scopes"] + ["config-profiles:update"]}, state)
    try:
        api.get_managed_config(
            state, consumers=("route-inspector",),
            api_call_fn=lambda *args: {},
        )
    except api.RemnawaveAPIError as exc:
        assert "scopes" in str(exc)
    else:
        raise AssertionError("a broadened legacy Route Inspector token was accepted")

with tempfile.TemporaryDirectory() as temp:
    # status-route-inspector must behave exactly like the other read-only status
    # actions and must not require a controlling TTY.
    state = Path(temp) / "missing-route-inspector.json"
    assert api.main(["status-route-inspector", "--state-file", str(state)]) == 10

# Extended+ provisions exactly one shared Server Deployment token. It uses
# ten exact per-endpoint scopes, excludes user-list/computed-config extras and
# retires old project-managed per-feature tokens after the new token is stored.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp) / "remnawave"
    config_state = root / "api.json"
    legacy_whitelist = root / "client-whitelist-api.json"
    legacy_hosts = root / "client-host-inspector-api.json"
    legacy_routes = root / "route-inspector-api.json"
    legacy_settings = root / "subscription-settings-api.json"
    root.mkdir(mode=0o700)

    old_tokens = [
        {
            "url": API_URL, "token": "old-config-token", "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440010",
            "consumers": ["config-profiles"], "scopes": EXPECTED_SCOPES,
        },
        {
            "url": API_URL, "token": "old-template-token", "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440011",
            "consumers": ["subscription-templates"], "scopes": TEMPLATE_SCOPES,
        },
        {
            "url": API_URL, "token": "old-host-token", "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440012",
            "consumers": ["client-host-inspector"], "scopes": HOST_INSPECTOR_SCOPES,
        },
        {
            "url": API_URL, "token": "old-route-token", "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440013",
            "consumers": ["route-inspector"],
            "scopes": ["nodes:list", "config-profiles:list", "config-profiles:get"],
        },
        {
            "url": API_URL, "token": "old-settings-token", "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440014",
            "consumers": ["subscription-settings"], "scopes": SUBSCRIPTION_SETTINGS_SCOPES,
        },
    ]
    api.save_config(old_tokens[0], config_state)
    for path_item, token_data in zip(
        (legacy_whitelist, legacy_hosts, legacy_routes, legacy_settings), old_tokens[1:]
    ):
        api.save_config(token_data, path_item)

    shared_uuid = "550e8400-e29b-41d4-a716-446655440020"
    shared_secret = "one-shared-secret"
    calls = []

    def shared_http(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/auth/login"):
            return {"response": {"accessToken": ADMIN_JWT}}
        if url.endswith("/api/tokens/scopes"):
            return SCOPE_CATALOG
        if url.endswith("/api/tokens") and method == "POST":
            return {"response": {"uuid": shared_uuid, "token": shared_secret}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": [{"uuid": "profile-1", "name": "Production"}]}}
        if url.endswith("/api/subscription-templates"):
            return {"response": {"templates": [{"uuid": "template-1"}]}}
        if url.endswith("/api/hosts"):
            return {"response": []}
        if url.endswith("/api/subscription-settings"):
            return {"response": {"uuid": TOKEN_UUID, "responseRules": {"rules": []}, "hwidSettings": {}}}
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        if "/api/tokens/" in url and method == "DELETE":
            return {"response": {"isDeleted": True}}
        raise AssertionError((url, method, body))

    old_paths = (legacy_whitelist, legacy_hosts, legacy_routes, legacy_settings)
    with patch.object(api, "LEGACY_TOKEN_STATE_FILES", old_paths):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            saved = api.configure_extended_plus_tokens(
                config_state_file=config_state,
                whitelist_state_file=legacy_whitelist,
                host_inspector_state_file=legacy_hosts,
                url=API_URL,
                http_json_fn=shared_http,
                input_fn=lambda _prompt: "admin",
                password_fn=lambda _prompt: "admin-password",
            )

        expected_shared = [
            "config-profiles:list", "config-profiles:get", "config-profiles:update",
            "subscription-template:list", "subscription-template:get", "subscription-template:update",
            "hosts:list", "hosts:update",
            "subscription-settings:get", "subscription-settings:update",
            "nodes:list",
        ]
        posts = [call for call in calls if call[0].endswith("/api/tokens") and call[1] == "POST"]
        logins = [call for call in calls if call[0].endswith("/api/auth/login")]
        catalogs = [call for call in calls if call[0].endswith("/api/tokens/scopes")]
        assert len(posts) == len(logins) == len(catalogs) == 1
        payload = posts[0][3]
        assert payload == {
            "name": "server-deployment",
            "expiresInDays": 365,
            "scopes": expected_shared,
        }
        assert saved["config-profiles"] == saved["subscription-templates"]
        assert saved["client-host-inspector"] == saved["route-inspector"]
        assert saved["subscription-settings"] == saved["config-profiles"]
        assert saved["config-profiles"]["token"] == shared_secret
        assert saved["config-profiles"]["consumers"] == list(api.SHARED_TOKEN_CONSUMERS)
        assert "users:list" not in payload["scopes"]
        assert "config-profiles:get-computed" not in payload["scopes"]
        assert "*" not in payload["scopes"]
        assert "nodes:update" not in payload["scopes"]
        assert "hosts:update" in payload["scopes"]
        assert api.read_config(config_state)["token"] == shared_secret
        assert not legacy_whitelist.exists()
        assert not legacy_hosts.exists()
        assert not legacy_routes.exists()
        assert not legacy_settings.exists()
        assert len([call for call in calls if call[1] == "DELETE"]) == 5
        assert shared_secret not in output.getvalue()
        assert "admin-password" not in config_state.read_text(encoding="utf-8")
        assert os.stat(config_state).st_mode & 0o777 == 0o600
        assert os.stat(root).st_mode & 0o777 == 0o700

        # Every feature validates against the same file and same token.
        for consumer in api.SHARED_TOKEN_CONSUMERS:
            api._assert_token_consumers(api.read_config(config_state), (consumer,))

        # A supposedly shared token with optional or additional permissions is
        # rejected even when a single consumer asks to reuse it.
        try:
            api._assert_token_consumers(
                {**api.read_config(config_state), "scopes": expected_shared + ["users:list"]},
                ("config-profiles",),
            )
        except api.RemnawaveAPIError as exc:
            assert "exact reviewed least-privilege" in str(exc)
        else:
            raise AssertionError("shared token with an extra users:list scope was accepted")

        # Re-running Extended+ reuses the same token and does not log in/mint.
        calls.clear()
        reused = api.configure_extended_plus_tokens(
            config_state_file=config_state,
            whitelist_state_file=legacy_whitelist,
            host_inspector_state_file=legacy_hosts,
            url=API_URL,
            http_json_fn=shared_http,
            input_fn=lambda _prompt: (_ for _ in ()).throw(AssertionError("unexpected admin prompt")),
            password_fn=lambda _prompt: (_ for _ in ()).throw(AssertionError("unexpected password prompt")),
        )
        assert reused["config-profiles"] == saved["config-profiles"]
        assert not any(call[0].endswith("/api/auth/login") for call in calls)
        assert not any(call[0].endswith("/api/tokens") and call[1] == "POST" for call in calls)

# eGamesAPI can hand the one-time ADMIN JWT to the Server Deployment
# helper over stdin. The helper creates the scoped token without a second login.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "remnawave" / "api.json"
    calls = []
    shared_uuid = "550e8400-e29b-41d4-a716-446655440030"

    def installer_http(url, method, headers, body=None):
        calls.append((url, method, headers, body))
        if url.endswith("/api/tokens/scopes"):
            assert headers.get("Authorization") == "Bearer " + ADMIN_JWT
            return SCOPE_CATALOG
        if url.endswith("/api/tokens") and method == "POST":
            assert body["name"] == "server-deployment"
            return {"response": {"uuid": shared_uuid, "token": "installer-created-secret"}}
        if url.endswith("/api/config-profiles"):
            return {"response": {"configProfiles": [{"uuid": "profile-1"}]}}
        if url.endswith("/api/subscription-templates"):
            return {"response": {"templates": []}}
        if url.endswith("/api/hosts"):
            return {"response": []}
        if url.endswith("/api/subscription-settings"):
            return {"response": {"uuid": TOKEN_UUID, "responseRules": {"rules": []}}}
        if url.endswith("/api/nodes"):
            return {"response": {"nodes": []}}
        raise AssertionError((url, method, body))

    old_paths = tuple(Path(temp) / f"old-{i}.json" for i in range(4))
    with patch.object(api, "LEGACY_TOKEN_STATE_FILES", old_paths):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            saved = api.configure_shared_api(
                url=API_URL,
                state_file=state,
                admin_access_token=ADMIN_JWT,
                http_json_fn=installer_http,
            )
    assert saved["token"] == "installer-created-secret"
    assert saved["tokenUuid"] == shared_uuid
    assert not any(url.endswith("/api/auth/login") for url, *_ in calls)
    assert any(url.endswith("/api/tokens/scopes") for url, *_ in calls)
    assert "installer-created-secret" not in output.getvalue()

# The stdin CLI accepts only an ADMIN JWT and passes it straight through;
# it does not prompt for a second administrator login.
with patch.object(api, "sys") as fake_sys:
    fake_sys.stdin = io.StringIO(ADMIN_JWT + "\n")
    captured = {}
    original_configure_shared = api.configure_shared_api
    def capture_admin_session(**kwargs):
        captured.update(kwargs)
        return {"tokenSource": "server-deployment"}
    api.configure_shared_api = capture_admin_session
    try:
        assert api.main([
            "configure-from-admin-jwt", "--url", API_URL,
            "--state-file", "/tmp/server-deployment-api-test.json",
        ]) == 0
    finally:
        api.configure_shared_api = original_configure_shared
    assert captured["admin_access_token"] == ADMIN_JWT
    assert captured["url"] == API_URL

# All consumer state constants now resolve to one canonical credential file.
assert api.DEFAULT_CLIENT_WHITELIST_STATE_FILE == api.DEFAULT_STATE_FILE
assert api.DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE == api.DEFAULT_STATE_FILE
assert api.DEFAULT_ROUTE_INSPECTOR_STATE_FILE == api.DEFAULT_STATE_FILE
assert api.DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE == api.DEFAULT_STATE_FILE

# Shared API setup/status prompts follow the installer-selected locale.
os.environ["SD_LANGUAGE"] = "ru"
assert api._operator_text("Panel administrator login: ", "Логин администратора Panel: ") == "Логин администратора Panel: "
assert api._operator_text(
    "Requesting API scopes for {consumers}: {scopes}; token expires in {days} days.",
    "Запрашиваются разрешения API для {consumers}: {scopes}; срок действия токена — {days} дней.",
    consumers="config-profiles", scopes="config-profiles:list", days=30,
).startswith("Запрашиваются разрешения API")
os.environ["SD_LANGUAGE"] = "en"
assert api._operator_text("Panel administrator login: ", "Логин администратора Panel: ") == "Panel administrator login: "
if _original_language is None:
    os.environ.pop("SD_LANGUAGE", None)
else:
    os.environ["SD_LANGUAGE"] = _original_language

print("Shared Remnawave API tests passed.")
