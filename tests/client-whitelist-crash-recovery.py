#!/usr/bin/env python3
"""Crash-recovery contract tests for the Client Whitelist lifecycle.

Tests use a fake Remnawave Panel and private temporary state only. The suite
never contacts or mutates a live Panel or host service.
"""
from __future__ import annotations

import copy
import fcntl
import json
import hashlib
import base64
import ipaddress
import os
import select
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import remnawave_api  # noqa: E402
from routing import client_whitelist_actions as whitelist_actions  # noqa: E402
from routing import client_whitelist_candidate as whitelist_candidate  # noqa: E402
from routing import client_whitelist_lifecycle as lifecycle  # noqa: E402
from routing.whitelist import api as whitelist_api  # noqa: E402
from routing.common.models import NetworkRule  # noqa: E402
from routing.whitelist.dlc import (  # noqa: E402
    ExpandedClientList,
    _selected_dlc_tags_sha256,
    load_source_manifest,
    validate_ru_zone_overlap,
    write_expansion,
)


class FakePanel:
    def __init__(self):
        self.templates = {}
        self.calls = []
        self.unavailable = False
        for fmt, kind, field in (
            ("xray", "XRAY_JSON", "templateJson"),
            ("singbox", "SINGBOX", "templateJson"),
            ("mihomo", "MIHOMO", "encodedTemplateYaml"),
            ("stash", "STASH", "encodedTemplateYaml"),
            ("clash", "CLASH", "encodedTemplateYaml"),
        ):
            template_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "client-whitelist-crash/" + fmt))
            if fmt == "xray":
                payload = {
                    "templateJson": {
                        "outbounds": [{"tag": "proxy", "protocol": "vless", "settings": {}}],
                        "routing": {"rules": [{"owner": "operator", "outboundTag": "proxy"}]},
                    }
                }
            elif fmt == "singbox":
                payload = {
                    "templateJson": {
                        "outbounds": [{
                            "type": "vless",
                            "tag": "→ Remnawave",
                            "server": "proxy.example",
                            "server_port": 443,
                            "uuid": "00000000-0000-0000-0000-000000000000",
                        }],
                        "route": {"rules": []},
                    }
                }
            else:
                payload = {
                    "encodedTemplateYaml": "cHJveGllczogW10KcHJveHktZ3JvdXBzOgogIC0gbmFtZTogIuKGkiBSZW1uYXdhdmUiCiAgICB0eXBlOiBzZWxlY3QKICAgIHByb3hpZXM6IFtdCnJ1bGVzOgogIC0gTUFUQ0gs4oaSIFJlbW5hd2F2ZQo="
                }
            self.templates[template_uuid] = {
                "uuid": template_uuid, "name": "Fixture " + fmt,
                "templateType": kind, **payload,
            }

    def __call__(self, panel, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if self.unavailable:
            raise remnawave_api.RemnawaveAPIError("Panel unavailable")
        if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
            return {
                "total": len(self.templates),
                "templates": [
                    {
                        "uuid": item["uuid"], "name": item["name"],
                        "templateType": item["templateType"],
                        "viewPosition": index,
                    }
                    for index, item in enumerate(self.templates.values())
                ],
            }
        if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
            key = path.rsplit("/", 1)[1]
            return copy.deepcopy(self.templates[key])
        if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
            item = self.templates[body["uuid"]]
            item.update({k: copy.deepcopy(v) for k, v in body.items() if k != "uuid"})
            return {"updated": True}
        raise AssertionError((method, path))


def api_state(root: Path) -> Path:
    path = root / "state" / "remnawave" / "api.json"
    remnawave_api.save_config(
        {
            "url": "http://127.0.0.1:3000", "token": "fixture-token",
            "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440000",
            "consumers": ["subscription-templates"],
            "scopes": [
                "subscription-template:list",
                "subscription-template:get",
                "subscription-template:update",
            ],
        },
        path,
    )
    return path


def recovery_artifact_fixture(root: Path):
    """Build a trusted generated artifact and source fixtures for public APPLY tests."""
    fixture_dir = root / "source-config-fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fixture_dir.chmod(0o700)
    overrides_path = fixture_dir / "operator-overrides.json"
    provider_config_path = fixture_dir / "provider-config.json"
    manifest = load_source_manifest(
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
    )

    ru_zone = root / "ru.zone"
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, 1101)
    ]
    ru_zone.write_text("\n".join(rows) + "\n", encoding="utf-8")
    ru_meta = validate_ru_zone_overlap(
        [
            NetworkRule(ipaddress.ip_network(token))
            for token in manifest["client_whitelist"]["extra_cidrs"]
        ],
        ru_zone,
        minimum_records=1000,
    )
    expected = {
        "dlc_suffix_domains": 3,
        "combined_suffix_domains": 4,
        "exact_domains": 1,
        "total_domains": 5,
        "cidrs": len(manifest["client_whitelist"]["extra_cidrs"]),
    }
    artifact = ExpandedClientList(
        suffix_domains=tuple(
            f"suffix-{index:04d}.domain.invalid"
            for index in range(expected["combined_suffix_domains"])
        ),
        exact_domains=("host.suffix-0000.domain.invalid",),
        networks=tuple(sorted(
            f"198.18.{index}.0/24" for index in range(expected["cidrs"])
        )),
        source_metadata={
            "archive_sha256": manifest["source"]["archive_sha256"],
            "guide_sha256": manifest["guide"]["sha256"],
            "dlc_release": manifest["dlc"]["release"],
            "dlc_commit": manifest["dlc"]["commit"],
            "dlc_checkout_verified": True,
            "dlc_tags_sha256": _selected_dlc_tags_sha256(manifest["dlc"]["tags"]),
            "manual_sources": manifest["client_whitelist"]["_manual_sources"],
            "renderer_tags": {
                "xray_proxy": manifest["client_whitelist"]["proxy_tag"],
                "xray_direct": manifest["client_whitelist"]["direct_tag"],
            },
            "dlc_expansion": {
                "suffix_domains": expected["dlc_suffix_domains"],
                "exact_domains": expected["exact_domains"],
            },
            "expected_expansion": expected,
            "ru_zone": ru_meta,
        },
    )
    output = root / "state" / "client-whitelist.txt"
    write_expansion(
        output,
        artifact,
        overrides_path=overrides_path,
        expected_manifest=manifest,
    )
    return output, overrides_path, provider_config_path


def lifecycle_record(template, field, before, after):
    return {
        "format": next(fmt for fmt, typ in whitelist_api.TEMPLATE_TYPES.items() if typ == template["templateType"]),
        "template_type": template["templateType"],
        "name": template["name"],
        "uuid": template["uuid"],
        "field": field,
        "original_payload": copy.deepcopy(before),
        "original_sha256": whitelist_api._sha256(before),
        "managed_payload": copy.deepcopy(after),
        "managed_sha256": whitelist_api._sha256(after),
    }


def write_apply_recovery_backup(
    root: Path,
    record: dict,
    sidecar_payload: dict,
    *,
    sidecar_existed: bool = False,
    sidecar_raw_bytes: bytes | None = None,
) -> Path:
    backup = root / "backups" / "client-whitelist-apply-fixture.json"
    whitelist_api._atomic_private_json(
        backup,
        {
            "schema_version": 2,
            "kind": "server-deployment-client-whitelist",
            "created_at": lifecycle._now(),
            "templates": [{
                "format": record["format"],
                "template_type": record["template_type"],
                "name": record["name"],
                "uuid": record["uuid"],
                "payload": record["original_payload"],
                "sha256": record["original_sha256"],
            }],
            "singbox_sidecar": sidecar_payload,
            "singbox_sidecar_existed": sidecar_existed,
            "singbox_sidecar_raw_sha256": (
                whitelist_api._raw_sha256(sidecar_raw_bytes)
                if sidecar_raw_bytes is not None else None
            ),
            "singbox_sidecar_raw_bytes_b64": (
                base64.b64encode(sidecar_raw_bytes).decode("ascii")
                if sidecar_raw_bytes is not None else None
            ),
        },
    )
    return backup


def write_interrupted_state(state_path, panel, status="APPLYING", operation="APPLY", sidecar_path=None, third_party=False):
    # This fixture owns a fresh temporary lifecycle parent; create it privately
    # rather than depending on the production writer to chmod an existing path.
    Path(state_path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    empty_sidecar = {"schema_version": 1, "templates": {}}
    first = next(iter(panel.templates.values()))
    field = "templateJson"
    before = {field: copy.deepcopy(first[field])}
    after = {field: {"routing": {"rules": [{"owner": "client-whitelist"}]}}}
    record = lifecycle_record(first, field, before, after)
    previous = None
    backup = None
    if operation == "DISABLE":
        previous = {
            "schema_version": lifecycle.STATE_SCHEMA,
            "kind": lifecycle.STATE_KIND,
            "status": "ACTIVE",
            "created_at": lifecycle._now(),
            "updated_at": lifecycle._now(),
            "formats": [record["format"]],
            "templates": [record],
            "baseline_sidecar": copy.deepcopy(empty_sidecar),
            "baseline_sidecar_existed": False,
            "baseline_sidecar_raw_sha256": None,
            "baseline_sidecar_raw_bytes_b64": None,
            "managed_sidecar": copy.deepcopy(empty_sidecar),
            "managed_sidecar_existed": False,
            "managed_sidecar_raw_sha256": None,
            "managed_sidecar_raw_bytes_b64": None,
        }
        previous["state_sha256"] = whitelist_api._sha256(previous)
        status = "DISABLING"
        before, after = after, before
        backup = state_path.parent / "backups" / "client-whitelist-disable-fixture.json"
        whitelist_api._atomic_private_json(
            backup,
            {
                "schema_version": 2,
                "kind": "server-deployment-client-whitelist-disable",
                "created_at": lifecycle._now(),
                "templates": [{
                    "format": record["format"],
                    "template_type": record["template_type"],
                    "name": record["name"],
                    "uuid": record["uuid"],
                    "current_managed_payload": before,
                    "restore_payload": after,
                }],
                "managed_sidecar": empty_sidecar,
                "managed_sidecar_existed": False,
                "managed_sidecar_raw_sha256": None,
                "managed_sidecar_raw_bytes_b64": None,
                "baseline_sidecar": empty_sidecar,
                "baseline_sidecar_existed": False,
                "baseline_sidecar_raw_sha256": None,
                "baseline_sidecar_raw_bytes_b64": None,
            },
        )
    if operation == "APPLY":
        backup = write_apply_recovery_backup(root, record, empty_sidecar)
    resource = lifecycle._journal_resource(record, before, after)
    sidecar_before = lifecycle._journal_sidecar(empty_sidecar, False)
    sidecar_after = lifecycle._journal_sidecar(empty_sidecar, False)
    journal = lifecycle._build_transaction_journal(
        operation, previous, [resource], sidecar_before, empty_sidecar, False,
        backup=backup,
        sidecar_file=sidecar_path or (Path(state_path).parent / "sidecar.json"),
    )
    state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": status,
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": [record["format"]],
        "templates": [record],
        "baseline_sidecar": copy.deepcopy(empty_sidecar),
        "baseline_sidecar_existed": False,
        "baseline_sidecar_raw_sha256": None,
        "baseline_sidecar_raw_bytes_b64": None,
        "managed_sidecar": copy.deepcopy(
            sidecar_after["payload"] if operation == "APPLY" else sidecar_before["payload"]
        ),
        "managed_sidecar_existed": False,
        "managed_sidecar_raw_sha256": None,
        "managed_sidecar_raw_bytes_b64": None,
        "transaction_journal": journal,
    }
    lifecycle._write_state(state_path, state)
    first[field] = copy.deepcopy(after[field])
    if third_party:
        first[field] = {"operator": "third-party"}
    return first, before, after, journal


# A real child process creates a schema-valid, checksummed durable
# APPLYING journal and is forcibly killed immediately afterwards. The parent
# process then reads the same persisted state; it is not misrepresented as a
# post-Panel-PATCH crash test.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_path = root / "routing" / "lifecycle.json"
    child_code = r"""
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api
state_path = Path(sys.argv[2])
state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
before = {"templateJson": {}}
after = {"templateJson": {"a": 1}}
resource = {
    "format": "xray", "template_type": "XRAY_JSON", "name": "x",
    "uuid": "550e8400-e29b-41d4-a716-446655440000",
    "field": "templateJson",
    "before_payload": before, "before_sha256": api._sha256(before),
    "after_payload": after, "after_sha256": api._sha256(after),
}
backup_path = state_path.parent / "backups" / "client-whitelist-apply.json"
api._atomic_private_json(
    backup_path,
    {
        "schema_version": 2,
        "kind": "server-deployment-client-whitelist",
        "created_at": life._now(),
        "templates": [{
            "format": "xray", "template_type": "XRAY_JSON", "name": "x",
            "uuid": resource["uuid"], "payload": before, "sha256": api._sha256(before),
        }],
        "singbox_sidecar": {},
        "singbox_sidecar_existed": False,
        "singbox_sidecar_raw_sha256": None,
        "singbox_sidecar_raw_bytes_b64": None,
    },
)
sidecar_path = state_path.parent / "sidecar.json"
journal = life._build_transaction_journal(
    "APPLY", None, [resource], life._journal_sidecar({}, False), {}, False,
    backup=backup_path, sidecar_file=sidecar_path,
)
state = {
    "schema_version": life.STATE_SCHEMA, "kind": life.STATE_KIND,
    "status": "APPLYING", "created_at": life._now(),
    "updated_at": life._now(), "formats": ["xray"],
    "templates": [{
        "format": "xray", "template_type": "XRAY_JSON", "name": "x",
        "uuid": resource["uuid"], "field": "templateJson",
        "original_payload": before, "original_sha256": api._sha256(before),
        "managed_payload": after, "managed_sha256": api._sha256(after),
    }],
    "baseline_sidecar": {}, "baseline_sidecar_existed": False,
    "managed_sidecar": {}, "managed_sidecar_existed": False,
    "transaction_journal": journal,
}
life._write_state(state_path, state)
os.kill(os.getpid(), signal.SIGKILL)
"""
    child = subprocess.Popen([sys.executable, "-c", child_code, str(ROOT / "lib"), str(state_path)])
    assert child.wait() == -signal.SIGKILL
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    unsigned = {key: value for key, value in raw.items() if key != "state_sha256"}
    assert raw["status"] == "APPLYING"
    assert raw["transaction_journal"]["transaction_id"]
    assert raw["state_sha256"] == whitelist_api._sha256(unsigned)
    assert raw["transaction_journal"]["resources"][0]["before_sha256"] == whitelist_api._sha256({"templateJson": {}})



# Real subprocess SIGKILL immediately after its compensating Panel PATCH has
# committed to a disk-backed fake Panel. A new process then re-inventories
# the persisted Panel fixture and lifecycle journal and finishes recovery.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    panel_file = root / "routing" / "fake-panel.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    panel_file.parent.mkdir(parents=True, exist_ok=True)
    panel_file.write_text(json.dumps({live["uuid"]: live}), encoding="utf-8")
    patch_marker = root / "panel-patch-seen"
    child_result = root / "child-result.json"

    def persisted_panel_call(panel_arg, method, path, body=None):
        data = json.loads(panel_file.read_text(encoding="utf-8"))
        if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
            return {
                "total": len(data),
                "templates": [
                    {
                        "uuid": item["uuid"], "name": item["name"],
                        "templateType": item["templateType"],
                        "viewPosition": index,
                    }
                    for index, item in enumerate(data.values())
                ],
            }
        if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
            return copy.deepcopy(data[path.rsplit("/", 1)[1]])
        if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
            item = data[body["uuid"]]
            item.update({k: copy.deepcopy(v) for k, v in body.items() if k != "uuid"})
            temp = panel_file.with_suffix(".parent.tmp")
            temp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temp, panel_file)
            return {"updated": True}
        raise AssertionError((method, path))

    preflight = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_panel_call,
    )
    assert preflight["status"] == "READY", preflight
    assert any(item["classification"] == "AFTER" for item in preflight["resources"]), preflight

    child_code = r"""
import json
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api as whitelist_api
api_state, state_path, panel_path, sidecar_path = map(Path, sys.argv[2:6])
expected_tx, marker_path, result_path = sys.argv[6:9]
def panel_call(panel, method, path, body=None):
    data = json.loads(panel_path.read_text(encoding="utf-8"))
    if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
        return {
            "total": len(data),
            "templates": [
                {
                    "uuid": item["uuid"], "name": item["name"],
                    "templateType": item["templateType"],
                    "viewPosition": index,
                }
                for index, item in enumerate(data.values())
            ],
        }
    if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
        key = path.rsplit("/", 1)[1]
        return data[key]
    if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
        key = body["uuid"]
        data[key].update({k: v for k, v in body.items() if k != "uuid"})
        temp = panel_path.with_suffix(".child.tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, panel_path)
        marker = Path(marker_path)
        marker.write_text("PATCH committed by fake Panel adapter\\n", encoding="utf-8")
        with marker.open("rb") as stream:
            os.fsync(stream.fileno())
        # Kill only after the external fixture durably records the commit.
        os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError((method, path))
state = life._load_state(state_path)
try:
    result = life.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=state["state_sha256"],
        expected_transaction_id=expected_tx,
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel_call,
    )
    Path(result_path).write_text(json.dumps({"result": result}, default=str), encoding="utf-8")
except BaseException as exc:
    Path(result_path).write_text(json.dumps({"error_type": type(exc).__name__, "error": str(exc)}), encoding="utf-8")
    raise
"""
    child = subprocess.Popen([
        sys.executable, "-c", child_code, str(ROOT / "lib"),
        str(api), str(state_path), str(panel_file), str(sidecar),
        journal["transaction_id"], str(patch_marker), str(child_result),
    ])
    child_status = child.wait()
    assert child_status == -signal.SIGKILL, (
        f"recovery subprocess did not die at the fake Panel PATCH boundary: "
        f"returncode={child_status}, patch_seen={patch_marker.exists()}, "
        f"child_result={child_result.read_text(encoding='utf-8') if child_result.exists() else 'no result'}"
    )
    assert patch_marker.is_file(), "child was killed without a durable fake Panel PATCH marker"
    disk_panel = json.loads(panel_file.read_text(encoding="utf-8"))[live["uuid"]]
    assert disk_panel["templateJson"] == before["templateJson"]
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_panel_call,
    )
    assert preview["status"] == "READY", preview
    recovered = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_panel_call,
    )
    assert recovered["status"] == "OFF", recovered
    assert json.loads(panel_file.read_text(encoding="utf-8"))[live["uuid"]]["templateJson"] == before["templateJson"]

# For both APPLYING and DISABLING, every transaction participant must be
# classified before any compensation. A third-party value prevents ALL PATCH.
for state_status, operation in (("APPLYING", "APPLY"), ("DISABLING", "DISABLE")):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api = api_state(root)
        panel = FakePanel()
        sidecar = root / "routing" / "sidecar.json"
        state = root / "routing" / "lifecycle.json"
        live, before, after, journal = write_interrupted_state(
            state, panel, status=state_status, operation=operation,
            sidecar_path=sidecar, third_party=True,
        )
        preview = lifecycle.preview_recovery(
            client_whitelist_state_file=api, sidecar_file=sidecar,
            state_file=state, template_api_call_fn=panel,
        )
        assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"], preview
        patches = len([call for call in panel.calls if call[0] == "PATCH"])
        result = lifecycle.recover_interrupted_lifecycle(
            confirmed=True,
            expected_state_sha256=preview["state_sha256"],
            expected_transaction_id=journal["transaction_id"],
            client_whitelist_state_file=api,
            sidecar_file=sidecar,
            state_file=state,
            template_api_call_fn=panel,
        )
        assert result["status"] == "RECOVERY_REQUIRED", result
        assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches
        assert live["templateJson"] == {"operator": "third-party"}
        saved = lifecycle._load_state(state)
        assert saved["transaction_journal"]["transaction_id"] == journal["transaction_id"]

# A sidecar whose canonical SHA-256 matches neither journal image is
# classified THIRD; recovery must preserve its exact bytes and issue no Panel
# PATCH, even though the Panel resource itself is at the transaction AFTER.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    sidecar.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sidecar_payload = {
        "schema_version": 1,
        "templates": {
            "550e8400-e29b-41d4-a716-446655440099": [{"tag": "operator-owned"}]
        },
    }
    sidecar.write_text(json.dumps(sidecar_payload), encoding="utf-8")
    sidecar.chmod(0o600)
    third_party_sidecar_bytes = sidecar.read_bytes()
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"], preview
    observed_sidecar = next(
        item for item in preview["resources"]
        if item["resource"] == "singbox-sidecar"
    )
    assert observed_sidecar["classification"] == "THIRD", preview
    patches_before = len([call for call in panel.calls if call[0] == "PATCH"])
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "RECOVERY_REQUIRED", result
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches_before
    assert sidecar.read_bytes() == third_party_sidecar_bytes
    assert live["templateJson"] == after["templateJson"]


# SR-04: operator preservation is explicit, digest-bound, immutable, and
# does not mutate the third-party Sidecar or falsely transition lifecycle state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    sidecar.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sidecar_payload = {
        "schema_version": 1,
        "templates": {
            "550e8400-e29b-41d4-a716-446655440099": [{"tag": "operator-owned"}]
        },
    }
    sidecar.write_text(json.dumps(sidecar_payload), encoding="utf-8")
    sidecar.chmod(0o600)
    third_party_bytes = sidecar.read_bytes()
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    observation = next(item for item in preview["resources"] if item["resource"] == "singbox-sidecar")
    assert observation["classification"] == "THIRD"
    assert isinstance(observation["current_sha256"], str) and len(observation["current_sha256"]) == 64
    patches_before = len([call for call in panel.calls if call[0] == "PATCH"])
    resolution = lifecycle.resolve_recovery_drift(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        resource_id="singbox-sidecar",
        expected_current_sha256=observation["current_sha256"],
        action="PRESERVE_THIRD",
        reason="Preserve the operator-owned Sidecar bytes; do not overwrite them.",
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert resolution["status"] == "PRESERVED", resolution
    assert resolution["lifecycle_status"] == "RECOVERY_REQUIRED"
    assert resolution["can_recover"] is False
    assert resolution["panel_changed"] is False
    assert sidecar.read_bytes() == third_party_bytes
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches_before
    saved = lifecycle._load_state(state_path)
    assert saved["status"] == "RECOVERY_REQUIRED"
    refreshed = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    repeated = lifecycle.resolve_recovery_drift(
        confirmed=True,
        expected_state_sha256=refreshed["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        resource_id="singbox-sidecar",
        expected_current_sha256=observation["current_sha256"],
        action="PRESERVE_THIRD",
        reason="Preserve the operator-owned Sidecar bytes; do not overwrite them.",
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert repeated["status"] == "PRESERVED"
    assert repeated["resolution_file"] == resolution["resolution_file"]
    refreshed_sidecar = next(item for item in refreshed["resources"] if item["resource"] == "singbox-sidecar")
    assert refreshed_sidecar["operator_resolution_status"] == "CURRENT"
    assert refreshed_sidecar["operator_resolution"]["action"] == "PRESERVE_THIRD"
    blocked = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=refreshed["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert blocked["status"] == "RECOVERY_REQUIRED"
    assert sidecar.read_bytes() == third_party_bytes
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches_before

# The same operator API supports a third-party Panel template by exact
# FORMAT/UUID identity and canonical payload digest.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar, third_party=True,
    )
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    resource_id = "xray/" + live["uuid"]
    observation = next(item for item in preview["resources"] if item["resource"] == resource_id)
    assert observation["classification"] == "THIRD"
    reason = "Preserve the operator-edited Panel template pending separate remediation."
    action_preview = whitelist_actions.dispatch(
        "routing.clientwhitelist.preservethirdparty",
        "preview",
        resource_id=resource_id,
        reason=reason,
        action="PRESERVE_THIRD",
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert action_preview["status"] == "READY", action_preview
    result = whitelist_actions.dispatch(
        "routing.clientwhitelist.preservethirdparty",
        "apply",
        action_plan=action_preview["action_plan"],
        resource_id=resource_id,
        reason=reason,
        confirmed=True,
        expected_plan_sha256=action_preview["plan_sha256"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "PRESERVED", result
    assert result["lifecycle_status"] == "RECOVERY_REQUIRED"
    assert result["action_result"]["status"] == "verified"
    assert live["templateJson"] == {"operator": "third-party"}

# Exact AFTER is compensated to BEFORE. A second recovery preview is a
# no-op after the prior lifecycle checkpoint has been restored.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state, panel, operation="APPLY", sidecar_path=sidecar,
    )
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state, template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api,
        sidecar_file=sidecar,
        state_file=state,
        template_api_call_fn=panel,
    )
    assert result["status"] == "OFF", result
    assert live["templateJson"] == before["templateJson"]
    rolled_back_state = lifecycle._load_state(state)
    assert rolled_back_state["last_transaction"]["result"] == "ROLLED_BACK"
    archive_path = Path(rolled_back_state["last_transaction"]["journal_file"])
    assert archive_path.is_file()
    archive_raw = archive_path.read_bytes()
    assert hashlib.sha256(archive_raw).hexdigest() == rolled_back_state["last_transaction"]["journal_sha256"]
    assert json.loads(archive_raw.decode("utf-8"))["phase"] == "ROLLED_BACK"
    assert lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state, template_api_call_fn=panel,
    )["status"] == "NOT_REQUIRED"

# Panel outage is UNKNOWN and produces RECOVERY_REQUIRED without a PATCH.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state, panel, operation="APPLY", sidecar_path=sidecar,
    )
    panel.unavailable = True
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state, template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED"
    assert not preview["can_recover"]
    assert all(item["classification"] == "UNKNOWN" for item in preview["resources"] if item["resource"] != "singbox-sidecar")


# Interrupt the recovery process immediately after durable compensation intent.
# The restarted process must re-inventory and classify BEFORE state as a no-op,
# then safely finalize the prior OFF checkpoint.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    # Emulate the exact post-PATCH / pre-journal-progress durability window:
    # the Panel now contains BEFORE, while the journal still has COMPENSATING
    # intent. A killed recovery must be restartable from those durable facts.
    live["templateJson"] = copy.deepcopy(before["templateJson"])
    state = lifecycle._load_state(state_path)
    state["transaction_journal"]["phase"] = "COMPENSATING"
    state["transaction_journal"]["recovery_evidence"].append({
        "at": lifecycle._now(), "phase": "TEMPLATE_COMPENSATION_INTENT",
        "resource": "xray/" + live["uuid"],
        "expected_after_sha256": journal["resources"][0]["after_sha256"],
        "target_before_sha256": journal["resources"][0]["before_sha256"],
    })
    lifecycle._write_state(state_path, state)
    child_code = (
        "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    )
    child = subprocess.Popen([sys.executable, "-c", child_code])
    assert child.wait() == -signal.SIGKILL
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview
    sidecar_observation = next(
        item for item in preview["resources"]
        if item["resource"] == "singbox-sidecar"
    )
    assert sidecar_observation["classification"] == "BOTH", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "OFF"
    assert live["templateJson"] == before["templateJson"]


# A verified DISABLE COMMIT_INTENT finalizes OFF after a process restart.
# This fixture deliberately gives the sidecar identical BEFORE/AFTER images;
# recovery must classify it as BOTH, not incorrectly reject the commit intent.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="DISABLE", sidecar_path=sidecar,
    )
    live["templateJson"] = copy.deepcopy(after["templateJson"])
    # A DISABLE COMMIT_INTENT represents every resource at the transaction
    # after-image, including sidecar absence for this fixture.
    sidecar.unlink(missing_ok=True)
    state = lifecycle._load_state(state_path)
    state["transaction_journal"]["phase"] = "COMMIT_INTENT"
    lifecycle._write_state(state_path, state)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "OFF", result
    final_state = lifecycle._load_state(state_path)
    assert final_state["last_transaction"]["result"] == "COMMITTED"
    archive_path = Path(final_state["last_transaction"]["journal_file"])
    assert archive_path.is_file()
    archive_raw = archive_path.read_bytes()
    assert hashlib.sha256(archive_raw).hexdigest() == final_state["last_transaction"]["journal_sha256"]
    assert json.loads(archive_raw.decode("utf-8"))["phase"] == "COMMITTED"

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="DISABLE", sidecar_path=sidecar,
    )
    live["templateJson"] = copy.deepcopy(after["templateJson"])
    state = lifecycle._load_state(state_path)
    state["transaction_journal"]["phase"] = "COMMIT_INTENT"
    lifecycle._write_state(state_path, state)
    live["templateJson"] = {"operator": "drift-after-commit-intent"}
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED"
    before_patches = len([call for call in panel.calls if call[0] == "PATCH"])
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "RECOVERY_REQUIRED"
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == before_patches
    assert live["templateJson"] == {"operator": "drift-after-commit-intent"}


# A Panel template can also be a no-op transaction participant. Its
# identical before/after payload must classify as BOTH and satisfy COMMIT_INTENT
# only because the exact image proves both sides of the transaction.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    live["templateJson"] = copy.deepcopy(before["templateJson"])
    state = lifecycle._load_state(state_path)
    resource = state["transaction_journal"]["resources"][0]
    resource["after_payload"] = copy.deepcopy(resource["before_payload"])
    resource["after_sha256"] = resource["before_sha256"]
    state["templates"][0]["managed_payload"] = copy.deepcopy(
        state["templates"][0]["original_payload"]
    )
    state["templates"][0]["managed_sha256"] = state["templates"][0]["original_sha256"]
    state["transaction_journal"]["phase"] = "COMMIT_INTENT"
    lifecycle._write_state(state_path, state)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview
    assert all(item["classification"] == "BOTH" for item in preview["resources"]), preview
    patches_before = len([call for call in panel.calls if call[0] == "PATCH"])
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "ACTIVE", result
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches_before
    assert live["templateJson"] == before["templateJson"]


# A journal whose own schema/fingerprints do not validate is never used for
# compensation. The original state bytes remain intact and an adjacent,
# create-only diagnostic is emitted.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    state = lifecycle._load_state(state_path)
    state["transaction_journal"]["resources"][0]["after_sha256"] = "0" * 64
    lifecycle._write_state(state_path, state)
    corrupted_bytes = state_path.read_bytes()
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED"
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert result["status"] == "RECOVERY_REQUIRED"
    assert state_path.read_bytes() == corrupted_bytes
    evidence = Path(str(state_path) + ".recovery-evidence.json")
    assert evidence.is_file()
    assert json.loads(evidence.read_text(encoding="utf-8"))["classification"] == "UNKNOWN"
    assert not [call for call in panel.calls if call[0] == "PATCH"]


# A failed diagnostic write must be surfaced, not silently swallowed;
# the corrupted lifecycle bytes and Panel state remain untouched.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar,
    )
    state = lifecycle._load_state(state_path)
    state["transaction_journal"]["resources"][0]["after_sha256"] = "0" * 64
    lifecycle._write_state(state_path, state)
    original_bytes = state_path.read_bytes()
    evidence_path = Path(str(state_path) + ".recovery-evidence.json")
    original_atomic = whitelist_api._atomic_private_json

    def fail_evidence_write(path, document):
        if Path(path) == evidence_path:
            raise OSError("injected evidence write failure")
        return original_atomic(path, document)

    whitelist_api._atomic_private_json = fail_evidence_write
    try:
        try:
            lifecycle.recover_interrupted_lifecycle(
                confirmed=True,
                expected_state_sha256=lifecycle._load_state(state_path)["state_sha256"],
                expected_transaction_id=journal["transaction_id"],
                client_whitelist_state_file=api, sidecar_file=sidecar,
                state_file=state_path, template_api_call_fn=panel,
            )
        except lifecycle.ClientWhitelistLifecycleError as exc:
            assert "evidence could not be persisted" in str(exc)
        else:
            raise AssertionError("recovery swallowed a diagnostic evidence persistence failure")
    finally:
        whitelist_api._atomic_private_json = original_atomic
    assert state_path.read_bytes() == original_bytes
    assert not evidence_path.exists()
    assert not [call for call in panel.calls if call[0] == "PATCH"]


# Real APPLY entrypoint crash: the child enters enable_all_formats(),
# durably writes PATCH_INTENT, commits the Panel mutation to a disk-backed
# fixture, fsyncs it, and is SIGKILLed before the GET/read-back completes.
# A fresh process must infer the committed after-image and compensate it.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    panel_file = root / "routing" / "fake-panel.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_config_path = recovery_artifact_fixture(root)
    marker = root / "apply-patch-seen"
    child_result = root / "apply-child-result.json"
    template_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "client-whitelist-apply-entrypoint-crash"))
    field = "templateJson"
    before = {field: {"routing": {"rules": [{"owner": "operator"}]}}}
    after = {field: {"routing": {"rules": [{"owner": "client-whitelist"}]}}}
    template = {
        "uuid": template_uuid, "name": "Fixture Xray",
        "templateType": "XRAY_JSON", **copy.deepcopy(before),
    }
    panel_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_file.write_text(json.dumps({template_uuid: template}), encoding="utf-8")

    child_code = r"""
import json
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api as whitelist_api
api_state, state_path, panel_path, sidecar_path, backup_dir, marker_path, result_path, artifact_path, overrides_path, provider_config_path = map(Path, sys.argv[2:12])
template_uuid = sys.argv[12]
before = {"templateJson": {"routing": {"rules": [{"owner": "operator"}]}}}
after = {"templateJson": {"routing": {"rules": [{"owner": "client-whitelist"}]}}}
target = whitelist_api.DiscoveredTemplate("xray", template_uuid, "Fixture Xray", "XRAY_JSON")
operation = whitelist_api.TemplateOperation(
    target, "templateJson", before, after,
    whitelist_api._sha256(before), whitelist_api._sha256(after),
)
empty_sidecar = {"schema_version": 1, "templates": {}}
plan = whitelist_api.WhitelistPlan((operation,), empty_sidecar, empty_sidecar)
panel = {"url": "http://127.0.0.1:3000", "token": "fixture-token"}
def panel_call(_panel, method, path, body=None):
    data = json.loads(panel_path.read_text(encoding="utf-8"))
    if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
        return {"total": len(data), "templates": [
            {"uuid": item["uuid"], "name": item["name"],
             "templateType": item["templateType"], "viewPosition": 0}
            for item in data.values()
        ]}
    if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
        return data[path.rsplit("/", 1)[1]]
    if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
        data[body["uuid"]].update({k: v for k, v in body.items() if k != "uuid"})
        temp = panel_path.with_suffix(".child.tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        with temp.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temp, panel_path)
        dir_fd = os.open(panel_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        marker_path.write_text("APPLY PATCH committed\\n", encoding="utf-8")
        with marker_path.open("rb") as stream:
            os.fsync(stream.fileno())
        os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError((method, path))
life._panel_and_plan = lambda *args, **kwargs: (panel, plan)
try:
    life.enable_all_formats(
        str(artifact_path),
        confirmed=True,
        expected_plan_fingerprint=plan.summary()["plan_sha256"],
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar_path,
        state_file=state_path,
        backup_dir=backup_dir,
        template_api_call_fn=panel_call,
    )
    result_path.write_text(json.dumps({"unexpected": "returned"}), encoding="utf-8")
except BaseException as exc:
    result_path.write_text(json.dumps({"error": type(exc).__name__, "detail": str(exc)}), encoding="utf-8")
    raise
"""
    child = subprocess.Popen([
        sys.executable, "-c", child_code, str(ROOT / "lib"),
        str(api), str(state_path), str(panel_file), str(sidecar),
        str(backup_dir), str(marker), str(child_result),
        str(artifact_path), str(overrides_path), str(provider_config_path), template_uuid,
    ])
    child_status = child.wait()
    assert child_status == -signal.SIGKILL, (
        f"public APPLY subprocess did not die after its Panel PATCH: rc={child_status}, "
        f"marker={marker.exists()}, "
        f"child_result={child_result.read_text(encoding='utf-8') if child_result.exists() else 'no result'}"
    )
    assert marker.is_file()
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING"
    assert interrupted["transaction_journal"]["phase"] == "APPLYING"
    assert any(
        item["phase"] == "PATCH_INTENT"
        for item in interrupted["transaction_journal"]["recovery_evidence"]
    )
    disk_panel = json.loads(panel_file.read_text(encoding="utf-8"))[template_uuid]
    assert disk_panel[field] == after[field]

    def persisted_apply_panel(_panel, method, path, body=None):
        data = json.loads(panel_file.read_text(encoding="utf-8"))
        if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
            return {"total": len(data), "templates": [
                {"uuid": item["uuid"], "name": item["name"],
                 "templateType": item["templateType"], "viewPosition": 0}
                for item in data.values()
            ]}
        if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
            return copy.deepcopy(data[path.rsplit("/", 1)[1]])
        if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
            data[body["uuid"]].update({k: copy.deepcopy(v) for k, v in body.items() if k != "uuid"})
            temp = panel_file.with_suffix(".parent.tmp")
            temp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temp, panel_file)
            return {"updated": True}
        raise AssertionError((method, path))

    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_apply_panel,
    )
    assert preview["status"] == "READY", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=interrupted["transaction_journal"]["transaction_id"],
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_apply_panel,
    )
    assert result["status"] == "OFF", result
    assert json.loads(panel_file.read_text(encoding="utf-8"))[template_uuid][field] == before[field]
    assert lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=persisted_apply_panel,
    )["status"] == "NOT_REQUIRED"


# Real DISABLE entrypoint crash: the child performs the public lifecycle
# disable, commits its first Panel PATCH to a disk-backed adapter, then dies.
# A fresh process re-inventories and compensates to the prior ACTIVE snapshot.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    seed_panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    backup_dir = root / "routing" / "backups"
    panel_file = root / "routing" / "fake-panel.json"
    selected = next(
        item for item in seed_panel.templates.values()
        if item["templateType"] == "XRAY_JSON"
    )
    field = "templateJson"
    original_payload = {field: copy.deepcopy(selected[field])}
    managed_payload = {
        field: {
            "routing": {
                "rules": [
                    {"ruleTag": "server-deployment:client-whitelist:v1:fixture"}
                ]
            }
        }
    }
    selected[field] = copy.deepcopy(managed_payload[field])
    active_record = lifecycle_record(selected, field, original_payload, managed_payload)
    active_state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": [active_record["format"]],
        "templates": [active_record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}},
        "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}},
        "managed_sidecar_existed": False,
    }
    lifecycle._write_state(state_path, active_state)
    expected_state = lifecycle._load_state(state_path)
    panel_file.parent.mkdir(parents=True, exist_ok=True)
    panel_file.write_text(json.dumps(seed_panel.templates), encoding="utf-8")
    patch_marker = root / "disable-patch-seen"
    child_result = root / "disable-child-result.json"

    child_code = r"""
import json
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api as whitelist_api
api_state, state_path, panel_path, sidecar_path, backup_path = map(Path, sys.argv[2:7])
marker_path = Path(sys.argv[7])
expected_sha = sys.argv[8]
def panel_call(panel, method, path, body=None):
    data = json.loads(panel_path.read_text(encoding="utf-8"))
    if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
        return {
            "total": len(data),
            "templates": [
                {"uuid": item["uuid"], "name": item["name"],
                 "templateType": item["templateType"], "viewPosition": index}
                for index, item in enumerate(data.values())
            ],
        }
    if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
        return data[path.rsplit("/", 1)[1]]
    if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
        item = data[body["uuid"]]
        item.update({k: v for k, v in body.items() if k != "uuid"})
        temp = panel_path.with_suffix(".child.tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(temp, panel_path)
        marker_path.write_text("first DISABLE PATCH committed\\n", encoding="utf-8")
        with marker_path.open("rb") as stream:
            os.fsync(stream.fileno())
        os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError((method, path))
try:
    result = life.disable(
        confirmed=True,
        expected_state_sha256=expected_sha,
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar_path,
        backup_dir=backup_path,
        state_file=state_path,
        template_api_call_fn=panel_call,
    )
    Path(sys.argv[9]).write_text(json.dumps({"result": result}), encoding="utf-8")
except BaseException as exc:
    Path(sys.argv[9]).write_text(json.dumps({"error": type(exc).__name__, "detail": str(exc)}), encoding="utf-8")
    raise
"""
    child = subprocess.Popen([
        sys.executable, "-c", child_code, str(ROOT / "lib"),
        str(api), str(state_path), str(panel_file), str(sidecar), str(backup_dir),
        str(patch_marker), expected_state["state_sha256"], str(child_result),
    ])
    child_status = child.wait()
    assert child_status == -signal.SIGKILL, (
        f"public DISABLE subprocess did not die after its Panel PATCH: rc={child_status}, "
        f"marker={patch_marker.exists()}, "
        f"details={child_result.read_text(encoding='utf-8') if child_result.exists() else 'no child result'}"
    )
    assert patch_marker.is_file()
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "DISABLING"
    assert interrupted["transaction_journal"]["operation"] == "DISABLE"
    disk_templates = json.loads(panel_file.read_text(encoding="utf-8"))
    assert disk_templates[selected["uuid"]][field] == original_payload[field]

    def parent_panel_call(panel, method, path, body=None):
        data = json.loads(panel_file.read_text(encoding="utf-8"))
        if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
            return {
                "total": len(data),
                "templates": [
                    {"uuid": item["uuid"], "name": item["name"],
                     "templateType": item["templateType"], "viewPosition": index}
                    for index, item in enumerate(data.values())
                ],
            }
        if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
            return copy.deepcopy(data[path.rsplit("/", 1)[1]])
        if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH:
            item = data[body["uuid"]]
            item.update({k: copy.deepcopy(v) for k, v in body.items() if k != "uuid"})
            temp = panel_file.with_suffix(".parent.tmp")
            temp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temp, panel_file)
            return {"updated": True}
        raise AssertionError((method, path))

    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api, sidecar_file=sidecar,
        state_file=state_path, template_api_call_fn=parent_panel_call,
    )
    assert preview["status"] == "READY", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=interrupted["transaction_journal"]["transaction_id"],
        client_whitelist_state_file=api,
        sidecar_file=sidecar,
        state_file=state_path,
        template_api_call_fn=parent_panel_call,
    )
    assert result["status"] == "ACTIVE", result
    assert lifecycle._load_state(state_path)["status"] == "ACTIVE"
    final_template = json.loads(panel_file.read_text(encoding="utf-8"))[selected["uuid"]]
    assert final_template[field] == managed_payload[field]
    terminal = lifecycle._load_state(state_path)["last_transaction"]
    assert terminal["result"] == "ROLLED_BACK"
    archived = Path(terminal["journal_file"])
    assert archived.is_file()
    assert hashlib.sha256(archived.read_bytes()).hexdigest() == terminal["journal_sha256"]

# DISABLE must not commit OFF after a late operator edit made between
# per-template verification and COMMIT_INTENT. The complete final inventory
# detects the third value and compensation preserves it.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    backup_dir = root / "routing" / "backups"
    selected = next(
        item for item in panel.templates.values()
        if item["templateType"] == "XRAY_JSON"
    )
    field = "templateJson"
    original_payload = {field: copy.deepcopy(selected[field])}
    managed_payload = {
        field: {"routing": {"rules": [{"ruleTag": "server-deployment:client-whitelist:v1:fixture"}]}}
    }
    selected[field] = copy.deepcopy(managed_payload[field])
    active_record = {
        "format": "xray", "template_type": "XRAY_JSON",
        "name": selected["name"], "uuid": selected["uuid"], "field": field,
        "original_payload": original_payload,
        "original_sha256": whitelist_api._sha256(original_payload),
        "managed_payload": managed_payload,
        "managed_sha256": whitelist_api._sha256(managed_payload),
    }
    active_state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": [active_record["format"]],
        "templates": [active_record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}},
        "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}},
        "managed_sidecar_existed": False,
    }
    lifecycle._write_state(state_path, active_state)
    expected_state = lifecycle._load_state(state_path)
    third_party = {field: {"operator": "late-edit-after-sidecar-restore"}}
    operator_sidecar_bytes = (
        json.dumps(
            {"schema_version": 1, "templates": {
                selected["uuid"]: [{"tag": "operator-late-edit"}]
            }},
            ensure_ascii=False,
            indent=2,
        ) + "\n"
    ).encode("utf-8")
    original_restore = whitelist_api._restore_sidecar_bytes
    injected = {"done": False}

    def restore_then_operator_edit(
        path, raw_bytes, *, existed_before,
        expected_current_exists, expected_current_sha256,
    ):
        original_restore(
            path,
            raw_bytes,
            existed_before=existed_before,
            expected_current_exists=expected_current_exists,
            expected_current_sha256=expected_current_sha256,
        )
        if not injected["done"]:
            # Simulate an independent operator changing both participant types
            # after sidecar restore but before the full DISABLE commit inventory.
            Path(path).write_bytes(operator_sidecar_bytes)
            Path(path).chmod(0o600)
            panel.templates[selected["uuid"]][field] = copy.deepcopy(third_party[field])
            injected["done"] = True

    whitelist_api._restore_sidecar_bytes = restore_then_operator_edit
    try:
        try:
            lifecycle.disable(
                confirmed=True,
                expected_state_sha256=expected_state["state_sha256"],
                client_whitelist_state_file=api,
                sidecar_file=sidecar,
                backup_dir=backup_dir,
                state_file=state_path,
                template_api_call_fn=panel,
            )
        except lifecycle.ClientWhitelistLifecycleError:
            pass
        else:
            raise AssertionError("DISABLE committed OFF after a late Panel edit")
    finally:
        whitelist_api._restore_sidecar_bytes = original_restore
    assert injected["done"]
    assert sidecar.read_bytes() == operator_sidecar_bytes
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "RECOVERY_REQUIRED", interrupted
    assert "transaction_journal" in interrupted
    assert panel.templates[selected["uuid"]][field] == third_party[field]


# DISABLE creates its private recovery backup before journalling intent.
# If the first durable DISABLING-state write fails, the orphan backup is
# harmless, the ACTIVE state is byte-preserved, and no Panel PATCH occurs.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    backup_dir = root / "routing" / "backups"
    selected = next(
        item for item in panel.templates.values()
        if item["templateType"] == "XRAY_JSON"
    )
    field = "templateJson"
    original_payload = {field: copy.deepcopy(selected[field])}
    managed_payload = {
        field: {"routing": {"rules": [{"ruleTag": "server-deployment:client-whitelist:v1:fixture"}]}}
    }
    selected[field] = copy.deepcopy(managed_payload[field])
    active_record = {
        "format": "xray", "template_type": "XRAY_JSON",
        "name": selected["name"], "uuid": selected["uuid"], "field": field,
        "original_payload": original_payload,
        "original_sha256": whitelist_api._sha256(original_payload),
        "managed_payload": managed_payload,
        "managed_sha256": whitelist_api._sha256(managed_payload),
    }
    lifecycle._write_state(state_path, {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": [active_record["format"]],
        "templates": [active_record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}},
        "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}},
        "managed_sidecar_existed": False,
    })
    original_state_bytes = state_path.read_bytes()
    original_write_state = lifecycle._write_state

    def fail_disable_intent(path, state):
        if state.get("status") == "DISABLING":
            raise OSError("injected DISABLE journal fsync/write failure")
        return original_write_state(path, state)

    lifecycle._write_state = fail_disable_intent
    try:
        try:
            lifecycle.disable(
                confirmed=True,
                expected_state_sha256=lifecycle._load_state(state_path)["state_sha256"],
                client_whitelist_state_file=api,
                sidecar_file=sidecar,
                backup_dir=backup_dir,
                state_file=state_path,
                template_api_call_fn=panel,
            )
        except OSError as exc:
            assert "DISABLE journal" in str(exc)
        else:
            raise AssertionError("DISABLE proceeded after its intent journal write failed")
    finally:
        lifecycle._write_state = original_write_state
    assert list(backup_dir.glob("client-whitelist-*.json")), "pre-journal recovery backup missing"
    assert state_path.read_bytes() == original_state_bytes
    assert lifecycle._load_state(state_path)["status"] == "ACTIVE"
    assert not lifecycle._load_state(state_path).get("transaction_journal")
    assert not [call for call in panel.calls if call[0] == "PATCH"]


# Real subprocess SIGKILL immediately after the atomic sidecar exchange during
# recovery. The first process has durably written SIDECAR_COMPENSATION_INTENT;
# a fresh process must reclassify the on-disk raw bytes and finish idempotently.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    panel_path = root / "routing" / "fake-panel.json"
    child_result = root / "recovery-child-result.json"
    sidecar_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sidecar_path.parent.chmod(0o700)

    template_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "client-whitelist-raw-sidecar-sigkill"))
    baseline_sidecar = {
        "schema_version": 1,
        "templates": {
            template_uuid: [{"tag": "baseline", "remark": "café"}],
        },
    }
    managed_sidecar = {
        "schema_version": 1,
        "templates": {
            template_uuid: [{"tag": "managed", "remark": "λ"}],
        },
    }
    baseline_raw = (
        json.dumps(baseline_sidecar, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    managed_raw = json.dumps(
        managed_sidecar, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert json.loads(baseline_raw) == baseline_sidecar
    assert json.loads(managed_raw) == managed_sidecar
    sidecar_path.write_bytes(managed_raw)
    sidecar_path.chmod(0o600)

    template = {
        "uuid": template_uuid,
        "name": "Fixture Xray",
        "templateType": "XRAY_JSON",
        "templateJson": {"routing": {"rules": [{"owner": "operator"}]}},
    }
    before_payload = {"templateJson": copy.deepcopy(template["templateJson"])}
    after_payload = {
        "templateJson": {"routing": {"rules": [{"owner": "client-whitelist"}]}}
    }
    template["templateJson"] = copy.deepcopy(after_payload["templateJson"])
    panel_path.write_text(json.dumps({template_uuid: template}), encoding="utf-8")
    panel_path.chmod(0o600)

    record = lifecycle_record(template, "templateJson", before_payload, after_payload)
    resource = lifecycle._journal_resource(record, before_payload, after_payload)
    apply_backup = write_apply_recovery_backup(
        root,
        record,
        baseline_sidecar,
        sidecar_existed=True,
        sidecar_raw_bytes=baseline_raw,
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY",
        None,
        [resource],
        lifecycle._journal_sidecar(baseline_sidecar, True, baseline_raw),
        managed_sidecar,
        True,
        backup=apply_backup,
        sidecar_after_raw_bytes=managed_raw,
        sidecar_file=sidecar_path,
    )
    state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "APPLYING",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": ["xray"],
        "templates": [record],
        "baseline_sidecar": baseline_sidecar,
        "baseline_sidecar_existed": True,
        "baseline_sidecar_raw_sha256": whitelist_api._raw_sha256(baseline_raw),
        "baseline_sidecar_raw_bytes_b64": base64.b64encode(baseline_raw).decode("ascii"),
        "managed_sidecar": managed_sidecar,
        "managed_sidecar_existed": True,
        "managed_sidecar_raw_sha256": whitelist_api._raw_sha256(managed_raw),
        "managed_sidecar_raw_bytes_b64": base64.b64encode(managed_raw).decode("ascii"),
        "transaction_journal": journal,
    }
    lifecycle._write_state(state_path, state)

    child_code = r"""
import json
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api
api_path, state_path, panel_path, sidecar_path, result_path = map(Path, sys.argv[2:7])
mode = sys.argv[7]

def panel_call(_panel, method, path, body=None):
    data = json.loads(panel_path.read_text(encoding="utf-8"))
    if method == "GET" and path == api.TEMPLATE_LIST_PATH:
        return {
            "total": len(data),
            "templates": [
                {"uuid": item["uuid"], "name": item["name"],
                 "templateType": item["templateType"], "viewPosition": index}
                for index, item in enumerate(data.values())
            ],
        }
    if method == "GET" and path.startswith(api.TEMPLATE_LIST_PATH + "/"):
        return data[path.rsplit("/", 1)[1]]
    if method == "PATCH" and path == api.TEMPLATE_LIST_PATH:
        data[body["uuid"]].update({
            key: value for key, value in body.items() if key != "uuid"
        })
        temp_file = panel_path.with_name(panel_path.name + ".tmp")
        with temp_file.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_file, panel_path)
        directory_fd = os.open(
            panel_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return {"updated": True}
    raise AssertionError((method, path))

if mode == "kill-after-exchange":
    real_renameat2_at = api._renameat2_at
    def rename_then_kill(directory_fd, source, destination, flags):
        result = real_renameat2_at(directory_fd, source, destination, flags)
        if flags == 2 and destination == sidecar_path.name:
            os.kill(os.getpid(), signal.SIGKILL)
        return result
    api._renameat2_at = rename_then_kill

state = life._load_state(state_path)
preview = life.preview_recovery(
    client_whitelist_state_file=api_path,
    sidecar_file=sidecar_path,
    state_file=state_path,
    template_api_call_fn=panel_call,
)
assert preview["status"] == "READY", preview
assert preview["can_recover"], preview
result = life.recover_interrupted_lifecycle(
    confirmed=True,
    expected_state_sha256=preview["state_sha256"],
    expected_transaction_id=state["transaction_journal"]["transaction_id"],
    client_whitelist_state_file=api_path,
    sidecar_file=sidecar_path,
    state_file=state_path,
    template_api_call_fn=panel_call,
)
result_path.write_text(json.dumps(result), encoding="utf-8")
"""
    child_args = [
        sys.executable,
        "-c",
        child_code,
        str(ROOT / "lib"),
        str(api_path),
        str(state_path),
        str(panel_path),
        str(sidecar_path),
        str(child_result),
    ]
    killed = subprocess.Popen([*child_args, "kill-after-exchange"])
    assert killed.wait() == -signal.SIGKILL, "recovery process did not die after raw sidecar exchange"

    # The exchange happened but the old managed inode remains as an orphaned
    # temporary path because the killed process never completed cleanup/fsync.
    assert sidecar_path.read_bytes() == baseline_raw
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING"
    assert interrupted["transaction_journal"]["phase"] == "COMPENSATING"
    assert any(
        item["phase"] == "SIDECAR_COMPENSATION_INTENT"
        for item in interrupted["transaction_journal"]["recovery_evidence"]
    )
    disk_panel = json.loads(panel_path.read_text(encoding="utf-8"))[template_uuid]
    assert disk_panel["templateJson"] == before_payload["templateJson"]
    orphaned = [
        item for item in sidecar_path.parent.glob(".sidecar.json.*")
        if item.is_file() and item.read_bytes() == managed_raw
    ]
    assert orphaned, "the crash-left prior inode was not retained as evidence"

    # A new interpreter reloads the durable state and file-backed Panel. It
    # observes exact BEFORE/BOTH images, performs no second PATCH, archives the
    # transaction and restores OFF; the next preview is NOT_REQUIRED.
    resumed = subprocess.Popen([*child_args, "recover"])
    assert resumed.wait() == 0, (
        child_result.read_text(encoding="utf-8") if child_result.exists() else "recovery child returned no result"
    )
    child_output = json.loads(child_result.read_text(encoding="utf-8"))
    assert child_output["status"] == "OFF", child_output
    assert sidecar_path.read_bytes() == baseline_raw
    final_state = lifecycle._load_state(state_path)
    assert final_state["status"] == "OFF"
    assert "transaction_journal" not in final_state
    assert lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("terminal recovery preview attempted a Panel request")
        ),
    )["status"] == "NOT_REQUIRED"


# Each of the five Panel PATCH boundaries is independently SIGKILLed for
# public APPLY and public DISABLE. Every recovery runs in a fresh interpreter
# and reloads the persistent file-backed Panel plus checksummed journal.
persistent_transaction_child = r"""
import base64
import copy
import fcntl
import json
import os
import signal
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
from routing.whitelist import api
api_path, state_path, panel_path, sidecar_path, backup_dir, artifact_path, overrides_path, provider_path, result_path = map(Path, sys.argv[2:11])
mode = sys.argv[11]
crash_at = int(sys.argv[12])
ready_fd = int(sys.argv[13]) if len(sys.argv) > 13 else -1
release_fd = int(sys.argv[14]) if len(sys.argv) > 14 else -1
reconcile_expected_state_sha256 = sys.argv[15] if len(sys.argv) > 15 else None
reconcile_expected_sha256 = sys.argv[16] if len(sys.argv) > 16 else None
panel_credentials = {"url": "http://127.0.0.1:3000", "token": "fixture-token"}
patches = {"count": 0}
faults = {"raised_once": False, "paused_once": False}

def panel_call(_panel, method, path, body=None):
    data = json.loads(panel_path.read_text(encoding="utf-8"))
    if method == "GET" and path == api.TEMPLATE_LIST_PATH:
        return {
            "total": len(data),
            "templates": [
                {"uuid": item["uuid"], "name": item["name"],
                 "templateType": item["templateType"], "viewPosition": index}
                for index, item in enumerate(data.values())
            ],
        }
    if method == "GET" and path.startswith(api.TEMPLATE_LIST_PATH + "/"):
        return copy.deepcopy(data[path.rsplit("/", 1)[1]])
    if method == "PATCH" and path == api.TEMPLATE_LIST_PATH:
        if (
            mode in {"apply-rollback-race", "disable-compensation-race"}
            and patches["count"] == 1
            and not faults["raised_once"]
        ):
            faults["raised_once"] = True
            raise RuntimeError("Agent 11 injected second-PATCH failure for compensation race")
        data[body["uuid"]].update({
            key: copy.deepcopy(value) for key, value in body.items() if key != "uuid"
        })
        temp_file = panel_path.with_name(panel_path.name + ".tmp")
        with temp_file.open("w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_file, panel_path)
        directory_fd = os.open(
            panel_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        patches["count"] += 1
        if (
            mode == "disable-timeout-after-commit"
            and patches["count"] == crash_at
            and crash_at > 0
            and not faults["raised_once"]
        ):
            faults["raised_once"] = True
            raise RuntimeError("Claude N-1 injected timeout after committed Panel PATCH")
        if (
            mode in {"apply", "update", "disable"}
            and patches["count"] == 1
            and ready_fd >= 0
            and not faults["paused_once"]
        ):
            faults["paused_once"] = True
            os.write(ready_fd, b"A")
            if os.read(release_fd, 1) != b"R":
                raise SystemExit(81)
        if mode in {"apply", "update", "disable"} and patches["count"] == crash_at:
            os.kill(os.getpid(), signal.SIGKILL)
        return {"updated": True}
    raise AssertionError((method, path))

real_write_state = life._write_state
if mode in {
    "apply-final-active-io-failure",
    "apply-final-active-data-write-failure",
    "apply-final-active-file-fsync-failure",
    "apply-final-active-directory-fsync-failure",
    "apply-final-active-replace-failure",
}:
    def fail_final_active_checkpoint_once(path, state):
        terminal_active = (
            state.get("status") == "ACTIVE"
            and not state.get("transaction_journal")
            and state.get("last_transaction", {}).get("operation") == "APPLY"
        )
        if terminal_active and not faults["raised_once"]:
            faults["raised_once"] = True
            if mode == "apply-final-active-io-failure":
                raise OSError(28, "Claude N-3 injected final ACTIVE checkpoint failure")
            if mode == "apply-final-active-data-write-failure":
                real_write = api.os.write
                def fail_payload_write_once(fd, payload):
                    if b'"status": "ACTIVE"' in payload and b'"operation": "APPLY"' in payload:
                        raise OSError(28, "Claude N-3 injected state payload write failure")
                    return real_write(fd, payload)
                api.os.write = fail_payload_write_once
                try:
                    return real_write_state(path, state)
                finally:
                    api.os.write = real_write
            if mode in {"apply-final-active-file-fsync-failure", "apply-final-active-directory-fsync-failure"}:
                real_fsync = api.os.fsync
                target_call = 1 if mode == "apply-final-active-file-fsync-failure" else 2
                calls = {"count": 0}
                def fail_selected_fsync(fd):
                    calls["count"] += 1
                    if calls["count"] == target_call:
                        raise OSError(28, "Claude N-3 injected state fsync failure")
                    return real_fsync(fd)
                api.os.fsync = fail_selected_fsync
                try:
                    return real_write_state(path, state)
                finally:
                    api.os.fsync = real_fsync
            if mode == "apply-final-active-replace-failure":
                real_replace = os.replace
                def fail_state_replace_once(source, destination, *args, **kwargs):
                    destination_path = Path(destination)
                    parent_matches = False
                    destination_fd = kwargs.get("dst_dir_fd")
                    if destination_fd is not None:
                        destination_info = os.fstat(destination_fd)
                        parent_info = path.parent.stat(follow_symlinks=False)
                        parent_matches = (
                            destination_info.st_dev, destination_info.st_ino
                        ) == (parent_info.st_dev, parent_info.st_ino)
                    if Path(destination) == path or (
                        destination_path.name == path.name and parent_matches
                    ):
                        raise OSError(5, "Claude N-3 injected atomic state replacement failure")
                    return real_replace(source, destination, *args, **kwargs)
                os.replace = fail_state_replace_once
                try:
                    return real_write_state(path, state)
                finally:
                    os.replace = real_replace
        return real_write_state(path, state)
    life._write_state = fail_final_active_checkpoint_once
elif mode == "apply-rollback-race":
    real_rollback = api._rollback
    def pause_apply_rollback(*args, **kwargs):
        os.write(ready_fd, b"A")
        if os.read(release_fd, 1) != b"R":
            raise SystemExit(82)
        return real_rollback(*args, **kwargs)
    api._rollback = pause_apply_rollback
elif mode == "disable-compensation-race":
    def pause_disable_compensation(path, state):
        result = real_write_state(path, state)
        journal = state.get("transaction_journal")
        events = journal.get("recovery_evidence", []) if isinstance(journal, dict) else []
        if (
            not faults["paused_once"]
            and state.get("status") == "DISABLING"
            and isinstance(journal, dict)
            and journal.get("phase") == "COMPENSATING"
            and events
            and events[-1].get("phase") == "COMPENSATION_INTENT"
        ):
            faults["paused_once"] = True
            os.write(ready_fd, b"C")
            if os.read(release_fd, 1) != b"R":
                raise SystemExit(83)
        return result
    life._write_state = pause_disable_compensation
elif mode == "apply-after-readback":
    def kill_before_patch_verified_state_write(path, state):
        journal = state.get("transaction_journal")
        events = journal.get("recovery_evidence", []) if isinstance(journal, dict) else []
        if events and events[-1].get("phase") == "PATCH_VERIFIED":
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write_state(path, state)
    life._write_state = kill_before_patch_verified_state_write
elif mode == "apply-before-active-state":
    def kill_before_active_state_write(path, state):
        if (
            state.get("status") == "ACTIVE"
            and state.get("last_transaction", {}).get("result") == "COMMITTED"
            and not state.get("transaction_journal")
        ):
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write_state(path, state)
    life._write_state = kill_before_active_state_write
elif mode == "disable-before-journal":
    def kill_before_disable_journal_write(path, state):
        if state.get("status") == "DISABLING" and state.get("transaction_journal"):
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write_state(path, state)
    life._write_state = kill_before_disable_journal_write
elif mode == "disable-after-journal":
    def persist_journal_then_kill(path, state):
        result = real_write_state(path, state)
        if (
            state.get("status") == "DISABLING"
            and state.get("transaction_journal", {}).get("phase") == "PREPARED"
        ):
            os.kill(os.getpid(), signal.SIGKILL)
        return result
    life._write_state = persist_journal_then_kill
elif mode == "disable-before-commit-intent":
    def kill_before_commit_intent_write(path, state):
        if (
            state.get("status") == "DISABLING"
            and state.get("transaction_journal", {}).get("phase") == "COMMIT_INTENT"
        ):
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write_state(path, state)
    life._write_state = kill_before_commit_intent_write
elif mode == "disable-before-off-state":
    def kill_before_off_state_write(path, state):
        if (
            state.get("status") == "OFF"
            and state.get("last_transaction", {}).get("result") == "COMMITTED"
            and not state.get("transaction_journal")
        ):
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write_state(path, state)
    life._write_state = kill_before_off_state_write
elif mode in {"apply-during-active-state", "disable-during-off-state"}:
    # Kill after the terminal JSON temp file has been fully written/fsynced but
    # immediately before its atomic replace. The prior transitional state and
    # journal archive must remain recoverable.
    real_replace = os.replace
    terminal_status = "ACTIVE" if mode == "apply-during-active-state" else "OFF"
    expected_operation = "APPLY" if terminal_status == "ACTIVE" else "DISABLE"
    def kill_before_terminal_state_replace(source, destination, *args, **kwargs):
        destination_path = Path(destination)
        destination_fd = kwargs.get("dst_dir_fd")
        parent_matches = False
        if destination_fd is not None:
            destination_info = os.fstat(destination_fd)
            parent_info = state_path.parent.stat(follow_symlinks=False)
            parent_matches = (
                destination_info.st_dev, destination_info.st_ino
            ) == (parent_info.st_dev, parent_info.st_ino)
        if Path(destination) == state_path or (
            destination_path.name == state_path.name and parent_matches
        ):
            source_fd = kwargs.get("src_dir_fd")
            if source_fd is not None and not Path(source).is_absolute():
                candidate_fd = os.open(source, os.O_RDONLY, dir_fd=source_fd)
                with os.fdopen(candidate_fd, "r", encoding="utf-8") as candidate_stream:
                    candidate = json.load(candidate_stream)
            else:
                candidate = json.loads(Path(source).read_text(encoding="utf-8"))
            if (
                candidate.get("status") == terminal_status
                and candidate.get("last_transaction", {}).get("operation") == expected_operation
                and candidate.get("last_transaction", {}).get("result") == "COMMITTED"
                and not candidate.get("transaction_journal")
            ):
                os.kill(os.getpid(), signal.SIGKILL)
        return real_replace(source, destination, *args, **kwargs)
    os.replace = kill_before_terminal_state_replace
elif mode in {"apply-after-active-state", "disable-after-off-state"}:
    # Kill immediately after the terminal state file and parent directory have
    # been fsynced, before the public operation can write its result/cleanup.
    terminal_status = "ACTIVE" if mode == "apply-after-active-state" else "OFF"
    expected_operation = "APPLY" if terminal_status == "ACTIVE" else "DISABLE"
    def persist_terminal_then_kill(path, state):
        result = real_write_state(path, state)
        if (
            state.get("status") == terminal_status
            and state.get("last_transaction", {}).get("operation") == expected_operation
            and state.get("last_transaction", {}).get("result") == "COMMITTED"
            and not state.get("transaction_journal")
        ):
            os.kill(os.getpid(), signal.SIGKILL)
        return result
    life._write_state = persist_terminal_then_kill

if mode.startswith("apply") or mode == "update":
    current = json.loads(panel_path.read_text(encoding="utf-8"))
    empty_sidecar = {"schema_version": 1, "templates": {}}
    operations = []
    for fmt in api.FORMATS:
        template_type = api.TEMPLATE_TYPES[fmt]
        template = next(item for item in current.values() if item["templateType"] == template_type)
        field = api.TEMPLATE_FIELDS[fmt]
        before = {field: copy.deepcopy(template[field])}
        if field == "templateJson":
            after = {
                field: {
                    "routing": {"rules": [{
                        "owner": "client-whitelist-v2" if mode == "update" else "client-whitelist",
                        "format": fmt,
                    }]},
                    "remnawave": {"addVirtualHostAsOutbound": True},
                }
            }
        else:
            prefix = "managed-v2:" if mode == "update" else "managed:"
            after = {field: base64.b64encode((prefix + fmt).encode()).decode("ascii")}
        target = api.DiscoveredTemplate(fmt, template["uuid"], template["name"], template_type)
        operations.append(api.TemplateOperation(
            target, field, before, after,
            api._sha256(before), api._sha256(after),
        ))
    next_sidecar = empty_sidecar
    if mode == "apply-sidecar-stage-kill":
        next_sidecar = {
            "schema_version": 1,
            "templates": {
                operations[0].target.uuid: [{"tag": "server-deployment:fixture", "remark": "stage-crash"}]
            },
        }
        real_renameat2_at = api._renameat2_at
        def kill_before_sidecar_publish(directory_fd, source, destination, flags):
            if flags == 1 and destination == sidecar_path.name:
                stage_path = sidecar_path.parent / source
                assert stage_path.is_file()
                marker_path = state_path.parent / "sidecar-stage-ready"
                marker_fd = os.open(marker_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    os.write(marker_fd, os.fsencode(stage_path))
                    os.fsync(marker_fd)
                finally:
                    os.close(marker_fd)
                os.kill(os.getpid(), signal.SIGKILL)
            return real_renameat2_at(directory_fd, source, destination, flags)
        api._renameat2_at = kill_before_sidecar_publish
    elif mode == "apply-sidecar-publish-kill":
        next_sidecar = {
            "schema_version": 1,
            "templates": {
                operations[0].target.uuid: [{"tag": "server-deployment:fixture", "remark": "publish-crash"}]
            },
        }
        real_renameat2_at = api._renameat2_at
        def exchange_then_kill(directory_fd, source, destination, flags):
            result = real_renameat2_at(directory_fd, source, destination, flags)
            if flags == 1 and destination == sidecar_path.name:
                os.kill(os.getpid(), signal.SIGKILL)
            return result
        api._renameat2_at = exchange_then_kill
    plan = api.WhitelistPlan(tuple(operations), empty_sidecar, next_sidecar)
    life._panel_and_plan = lambda *_args, **_kwargs: (panel_credentials, plan)
    result = life.enable_all_formats(
        str(artifact_path),
        confirmed=True,
        expected_plan_fingerprint=plan.summary()["plan_sha256"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        backup_dir=backup_dir,
        template_api_call_fn=panel_call,
        overrides_path=overrides_path,
        provider_config_path=provider_path,
    )
elif mode.startswith("disable"):
    state = life._load_state(state_path)
    if mode == "disable-sidecar-restore-kill":
        real_renameat2_at = api._renameat2_at
        def exchange_then_kill(directory_fd, source, destination, flags):
            result = real_renameat2_at(directory_fd, source, destination, flags)
            if flags == 2 and destination == sidecar_path.name:
                os.kill(os.getpid(), signal.SIGKILL)
            return result
        api._renameat2_at = exchange_then_kill
    elif mode == "disable-sidecar-restore-timeout":
        real_renameat2_at = api._renameat2_at
        def exchange_then_timeout(directory_fd, source, destination, flags):
            result = real_renameat2_at(directory_fd, source, destination, flags)
            if flags == 2 and destination == sidecar_path.name and not faults["raised_once"]:
                faults["raised_once"] = True
                raise RuntimeError("Claude N-1 injected timeout after committed Sidecar restore exchange")
            return result
        api._renameat2_at = exchange_then_timeout
    result = life.disable(
        confirmed=True,
        expected_state_sha256=state["state_sha256"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        backup_dir=backup_dir,
        template_api_call_fn=panel_call,
    )
elif mode.startswith("recover"):
    if mode == "recover-race" and ready_fd >= 0:
        os.write(ready_fd, b"T")
    state = life._load_state(state_path)
    preview = life.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel_call,
    )
    if mode == "recover-barrier":
        os.write(ready_fd, b"P")
        if os.read(release_fd, 1) != b"R":
            raise SystemExit(84)
    if preview.get("status") == "NOT_REQUIRED":
        result = preview
    else:
        assert preview["status"] == "READY", preview
        try:
            result = life.recover_interrupted_lifecycle(
                confirmed=True,
                expected_state_sha256=preview["state_sha256"],
                expected_transaction_id=state["transaction_journal"]["transaction_id"],
                client_whitelist_state_file=api_path,
                sidecar_file=sidecar_path,
                state_file=state_path,
                template_api_call_fn=panel_call,
            )
        except life.ClientWhitelistLifecycleError as exc:
            if mode != "recover-barrier":
                raise
            result = {"status": "STALE", "error": str(exc)}
elif mode == "reconcile-race":
    real_snapshot = life._reconcile_snapshot
    def pause_reconcile_snapshot(**kwargs):
        snapshot = real_snapshot(**kwargs)
        if not faults["paused_once"]:
            faults["paused_once"] = True
            os.write(ready_fd, b"C")
            if os.read(release_fd, 1) != b"R":
                raise SystemExit(85)
        return snapshot
    life._reconcile_snapshot = pause_reconcile_snapshot
    try:
        result = life.reconcile_managed_state(
            confirmed=True,
            expected_state_sha256=reconcile_expected_state_sha256,
            expected_reconcile_sha256=reconcile_expected_sha256,
            client_whitelist_state_file=api_path,
            sidecar_file=sidecar_path,
            backup_dir=backup_dir,
            state_file=state_path,
            template_api_call_fn=panel_call,
        )
    except life.ClientWhitelistLifecycleError as exc:
        result = {"status": "BLOCKED", "error": str(exc)}
else:
    raise AssertionError(mode)
result_path.write_text(json.dumps(result), encoding="utf-8")
"""

# APPLY: kill after each ordered template PATCH, then require a fresh process
# to restore every participant to the OFF before-image.
for crash_at in range(1, 6):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api_path = api_state(root)
        panel = FakePanel()
        original_panel = copy.deepcopy(panel.templates)
        panel_path = root / "routing" / "fake-panel.json"
        state_path = root / "routing" / "lifecycle.json"
        sidecar_path = root / "routing" / "sidecar.json"
        backup_dir = root / "routing" / "backups"
        artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
        panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
        panel_path.chmod(0o600)
        result_path = root / "apply-recovery-result.json"
        child_args = [
            sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
            str(api_path), str(state_path), str(panel_path), str(sidecar_path),
            str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
            str(result_path),
        ]
        killed = subprocess.Popen([*child_args, "apply", str(crash_at)])
        assert killed.wait() == -signal.SIGKILL, f"APPLY did not SIGKILL at PATCH {crash_at}"
        interrupted = lifecycle._load_state(state_path)
        journal = interrupted["transaction_journal"]
        assert interrupted["status"] == "APPLYING"
        intent_events = [e for e in journal["recovery_evidence"] if e["phase"] == "PATCH_INTENT"]
        verified_events = [e for e in journal["recovery_evidence"] if e["phase"] == "PATCH_VERIFIED"]
        assert len(intent_events) == crash_at
        assert len(verified_events) == crash_at - 1
        disk_panel = json.loads(panel_path.read_text(encoding="utf-8"))
        after_uuids = {e["resource"] for e in intent_events}
        for resource in journal["resources"]:
            current = disk_panel[resource["uuid"]][resource["field"]]
            expected = resource["after_payload"] if resource["uuid"] in after_uuids else resource["before_payload"]
            assert current == expected[resource["field"]], (crash_at, resource["format"], current, expected)
        resumed = subprocess.Popen([*child_args, "recover", "0"])
        assert resumed.wait() == 0, f"APPLY recovery failed at PATCH {crash_at}"
        recovery_result = json.loads(result_path.read_text(encoding="utf-8"))
        assert recovery_result["status"] == "OFF", recovery_result
        assert json.loads(panel_path.read_text(encoding="utf-8")) == original_panel
        terminal = lifecycle._load_state(state_path)
        assert terminal["status"] == "OFF" and "transaction_journal" not in terminal

# DISABLE: kill after each ordered restore PATCH, then require a fresh process
# to compensate back to the full ACTIVE managed before-image.
for crash_at in range(1, 6):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api_path = api_state(root)
        panel = FakePanel()
        original_panel = copy.deepcopy(panel.templates)
        records = []
        formats = []
        for fmt in whitelist_api.FORMATS:
            template = next(item for item in panel.templates.values()
                            if item["templateType"] == whitelist_api.TEMPLATE_TYPES[fmt])
            field = whitelist_api.TEMPLATE_FIELDS[fmt]
            before = {field: copy.deepcopy(template[field])}
            if field == "templateJson":
                managed = {
                    field: {
                        "routing": {"rules": [{"owner": "client-whitelist", "format": fmt}]},
                        "remnawave": {"addVirtualHostAsOutbound": True},
                    }
                }
            else:
                managed = {field: base64.b64encode(("managed:" + fmt).encode()).decode("ascii")}
            records.append(lifecycle_record(template, field, before, managed))
            formats.append(fmt)
            template[field] = copy.deepcopy(managed[field])
        managed_panel = copy.deepcopy(panel.templates)
        panel_path = root / "routing" / "fake-panel.json"
        state_path = root / "routing" / "lifecycle.json"
        sidecar_path = root / "routing" / "sidecar.json"
        backup_dir = root / "routing" / "backups"
        panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
        panel_path.chmod(0o600)
        lifecycle._write_state(state_path, {
            "schema_version": lifecycle.STATE_SCHEMA,
            "kind": lifecycle.STATE_KIND,
            "status": "ACTIVE",
            "created_at": lifecycle._now(),
            "updated_at": lifecycle._now(),
            "formats": formats,
            "templates": records,
            "baseline_sidecar": {"schema_version": 1, "templates": {}},
            "baseline_sidecar_existed": False,
            "baseline_sidecar_raw_sha256": None,
            "baseline_sidecar_raw_bytes_b64": None,
            "managed_sidecar": {"schema_version": 1, "templates": {}},
            "managed_sidecar_existed": False,
            "managed_sidecar_raw_sha256": None,
            "managed_sidecar_raw_bytes_b64": None,
        })
        result_path = root / "disable-recovery-result.json"
        child_args = [
            sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
            str(api_path), str(state_path), str(panel_path), str(sidecar_path),
            str(backup_dir), str(root / "unused-artifact"), str(root / "unused-overrides"),
            str(root / "unused-provider"), str(result_path),
        ]
        killed = subprocess.Popen([*child_args, "disable", str(crash_at)])
        assert killed.wait() == -signal.SIGKILL, f"DISABLE did not SIGKILL at PATCH {crash_at}"
        interrupted = lifecycle._load_state(state_path)
        journal = interrupted["transaction_journal"]
        assert interrupted["status"] == "DISABLING"
        assert len([e for e in journal["recovery_evidence"] if e["phase"] == "PATCH_INTENT"]) == crash_at
        assert len([e for e in journal["recovery_evidence"] if e["phase"] == "PATCH_VERIFIED"]) == crash_at - 1
        disk_panel = json.loads(panel_path.read_text(encoding="utf-8"))
        after_uuids = {
            e["resource"].split("/", 1)[1]
            for e in journal["recovery_evidence"] if e["phase"] == "PATCH_INTENT"
        }
        for resource in journal["resources"]:
            current = disk_panel[resource["uuid"]][resource["field"]]
            expected = resource["after_payload"] if resource["uuid"] in after_uuids else resource["before_payload"]
            assert current == expected[resource["field"]], (crash_at, resource["format"], current, expected)
        resumed = subprocess.Popen([*child_args, "recover", "0"])
        assert resumed.wait() == 0, f"DISABLE recovery failed at PATCH {crash_at}"
        recovery_result = json.loads(result_path.read_text(encoding="utf-8"))
        assert recovery_result["status"] == "ACTIVE", recovery_result
        assert json.loads(panel_path.read_text(encoding="utf-8")) == managed_panel
        terminal = lifecycle._load_state(state_path)
        assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal
        preview = lifecycle.preview_recovery(
            client_whitelist_state_file=api_path,
            sidecar_file=sidecar_path,
            state_file=state_path,
            template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("terminal recovery preview attempted a Panel request")
            ),
        )
        assert preview["status"] == "NOT_REQUIRED"


def build_active_subprocess_fixture(root: Path, *, with_sidecar: bool):
    api_path = api_state(root)
    panel = FakePanel()
    original_panel = copy.deepcopy(panel.templates)
    records = []
    formats = []
    singbox_uuid = next(
        item["uuid"] for item in panel.templates.values()
        if item["templateType"] == "SINGBOX"
    )
    empty_sidecar = {"schema_version": 1, "templates": {}}
    baseline_sidecar = copy.deepcopy(empty_sidecar)
    managed_sidecar = copy.deepcopy(empty_sidecar)
    baseline_raw = None
    managed_raw = None
    if with_sidecar:
        baseline_sidecar = {
            "schema_version": 1,
            "templates": {singbox_uuid: [{"tag": "baseline", "remark": "baseline"}]},
        }
        managed_sidecar = {
            "schema_version": 1,
            "templates": {singbox_uuid: [{"tag": "managed", "remark": "managed"}]},
        }
        baseline_raw = (
            json.dumps(baseline_sidecar, ensure_ascii=False, indent=2) + "\n"
        ).encode("utf-8")
        managed_raw = json.dumps(
            managed_sidecar, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    for fmt in whitelist_api.FORMATS:
        template = next(
            item for item in panel.templates.values()
            if item["templateType"] == whitelist_api.TEMPLATE_TYPES[fmt]
        )
        field = whitelist_api.TEMPLATE_FIELDS[fmt]
        original = {field: copy.deepcopy(template[field])}
        if field == "templateJson":
            managed = {
                field: {
                    "routing": {"rules": [{"owner": "client-whitelist", "format": fmt}]},
                    "remnawave": {"addVirtualHostAsOutbound": True},
                }
            }
        else:
            managed = {
                field: base64.b64encode(("managed:" + fmt).encode()).decode("ascii")
            }
        records.append(lifecycle_record(template, field, original, managed))
        formats.append(fmt)
        template[field] = copy.deepcopy(managed[field])

    managed_panel = copy.deepcopy(panel.templates)
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    if managed_raw is not None:
        sidecar_path.write_bytes(managed_raw)
        sidecar_path.chmod(0o600)

    lifecycle._write_state(state_path, {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": formats,
        "templates": records,
        "artifact_sha256": "a" * 64,
        "delivery_fingerprint": "FIXTURE_DELIVERY",
        "scope_mode": "EXPLICIT_ALL_FIVE_FORMATS",
        "baseline_sidecar": baseline_sidecar,
        "baseline_sidecar_existed": with_sidecar,
        "baseline_sidecar_raw_sha256": (
            whitelist_api._raw_sha256(baseline_raw) if baseline_raw is not None else None
        ),
        "baseline_sidecar_raw_bytes_b64": (
            base64.b64encode(baseline_raw).decode("ascii") if baseline_raw is not None else None
        ),
        "managed_sidecar": managed_sidecar,
        "managed_sidecar_existed": with_sidecar,
        "managed_sidecar_raw_sha256": (
            whitelist_api._raw_sha256(managed_raw) if managed_raw is not None else None
        ),
        "managed_sidecar_raw_bytes_b64": (
            base64.b64encode(managed_raw).decode("ascii") if managed_raw is not None else None
        ),
    })
    state_bytes = state_path.read_bytes()
    return {
        "api_path": api_path,
        "panel_path": panel_path,
        "state_path": state_path,
        "sidecar_path": sidecar_path,
        "backup_dir": backup_dir,
        "original_panel": original_panel,
        "managed_panel": managed_panel,
        "state_bytes": state_bytes,
        "baseline_raw": baseline_raw,
        "managed_raw": managed_raw,
    }


# APPLY: kill after GET/read-back but before durable PATCH_VERIFIED.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    original_panel = copy.deepcopy(panel.templates)
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-readback-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-after-readback", "1"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL after read-back before PATCH_VERIFIED"
    interrupted = lifecycle._load_state(state_path)
    journal = interrupted["transaction_journal"]
    assert interrupted["status"] == "APPLYING"
    assert journal["recovery_evidence"][-1]["phase"] == "PATCH_INTENT"
    assert not any(e["phase"] == "PATCH_VERIFIED" for e in journal["recovery_evidence"])
    disk_panel = json.loads(panel_path.read_text(encoding="utf-8"))
    first = journal["resources"][0]
    assert disk_panel[first["uuid"]][first["field"]] == first["after_payload"][first["field"]]
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "OFF"
    assert json.loads(panel_path.read_text(encoding="utf-8")) == original_panel


# APPLY: SIGKILL immediately after raw sidecar RENAME_NOREPLACE publication
# and before directory fsync / read-back / SIDECAR_VERIFIED.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    original_panel = copy.deepcopy(panel.templates)
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-sidecar-publish-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-sidecar-publish-kill", "0"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL during raw sidecar publication"
    interrupted = lifecycle._load_state(state_path)
    journal = interrupted["transaction_journal"]
    assert journal["phase"] == "APPLYING"
    assert journal["recovery_evidence"][-1]["phase"] == "SIDECAR_INTENT"
    assert not any(e["phase"] == "SIDECAR_VERIFIED" for e in journal["recovery_evidence"])
    assert sidecar_path.read_bytes() == lifecycle._sidecar_raw_bytes(journal["sidecar_after"])
    assert json.loads(panel_path.read_text(encoding="utf-8")) != original_panel
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "OFF"
    assert not sidecar_path.exists()
    assert json.loads(panel_path.read_text(encoding="utf-8")) == original_panel


# APPLY: kill after durable COMMIT_INTENT and terminal archive, immediately
# before ACTIVE lifecycle state publication. Recovery must finalize ACTIVE
# only after independently inventorying all exact AFTER images again.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-active-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-before-active-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL before ACTIVE state publication"
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING"
    assert interrupted["transaction_journal"]["phase"] == "COMMIT_INTENT"
    archives = list(Path(str(state_path) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "ACTIVE"
    assert lifecycle._load_state(state_path)["status"] == "ACTIVE"


# DISABLE: SIGKILL after the durable DISABLING/PREPARED journal, before
# the first Panel PATCH. Recovery sees all participants at BEFORE and returns
# the exact prior ACTIVE managed checkpoint without issuing a Panel mutation.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-after-journal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-after-journal", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL after durable journal before first PATCH"
    interrupted = lifecycle._load_state(fixture["state_path"])
    assert interrupted["status"] == "DISABLING"
    assert interrupted["transaction_journal"]["phase"] == "PREPARED"
    assert not [
        event for event in interrupted["transaction_journal"]["recovery_evidence"]
        if event.get("phase") == "PATCH_INTENT"
    ]
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "ACTIVE"
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    assert lifecycle._load_state(fixture["state_path"])["status"] == "ACTIVE"


# DISABLE: SIGKILL after private backup publication but before the first
# durable DISABLING journal. The old ACTIVE state is byte-preserved and Panel
# remains fully managed; the orphan backup is safe and no PATCH has occurred.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-before-journal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-before-journal", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL after backup before journal"
    assert fixture["state_path"].read_bytes() == fixture["state_bytes"]
    assert lifecycle._load_state(fixture["state_path"])["status"] == "ACTIVE"
    backups = list(fixture["backup_dir"].glob("client-whitelist-*.json"))
    assert len(backups) == 1
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]


# DISABLE: SIGKILL after durable COMMIT_INTENT and terminal archive, directly
# before OFF state publication. Fresh-process recovery finalizes OFF only
# after verifying every exact Panel and sidecar AFTER image.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-before-off-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-before-off-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL before OFF state publication"
    interrupted = lifecycle._load_state(fixture["state_path"])
    assert interrupted["status"] == "DISABLING"
    assert interrupted["transaction_journal"]["phase"] == "COMMIT_INTENT"
    archives = list(Path(str(fixture["state_path"]) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "OFF"
    assert lifecycle._load_state(fixture["state_path"])["status"] == "OFF"


# DISABLE: SIGKILL immediately before durable COMMIT_INTENT after all
# template and sidecar restores/read-backs. Because the intent is not durable,
# fresh recovery must compensate back to prior ACTIVE, never infer OFF.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-before-commit-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-before-commit-intent", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL before durable COMMIT_INTENT"
    interrupted = lifecycle._load_state(fixture["state_path"])
    assert interrupted["status"] == "DISABLING"
    assert interrupted["transaction_journal"]["phase"] != "COMMIT_INTENT"
    disk_panel = json.loads(fixture["panel_path"].read_text(encoding="utf-8"))
    for resource in interrupted["transaction_journal"]["resources"]:
        assert disk_panel[resource["uuid"]][resource["field"]] == resource["after_payload"][resource["field"]]
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["status"] == "ACTIVE", result
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    assert lifecycle._load_state(fixture["state_path"])["status"] == "ACTIVE"


# DISABLE: SIGKILL after raw-byte baseline sidecar exchange. Recovery in a
# fresh process must restore the prior ACTIVE managed bytes and all managed
# templates, not assume the restore completed merely from the PATCH history.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=True)
    result_path = root / "disable-sidecar-restore-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-sidecar-restore-kill", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL during sidecar restore"
    interrupted = lifecycle._load_state(fixture["state_path"])
    assert interrupted["status"] == "DISABLING"
    assert any(
        item["phase"] == "SIDECAR_RESTORE_INTENT"
        for item in interrupted["transaction_journal"]["recovery_evidence"]
    )
    assert fixture["sidecar_path"].read_bytes() == fixture["baseline_raw"]
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "ACTIVE"
    assert fixture["sidecar_path"].read_bytes() == fixture["managed_raw"]
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    assert lifecycle._load_state(fixture["state_path"])["status"] == "ACTIVE"


# UPDATE from an existing ACTIVE checkpoint is a distinct recovery target:
# kill after the third template PATCH, then a fresh process must restore the
# prior managed ACTIVE images, not turn the lifecycle OFF.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    result_path = root / "update-recovery-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(artifact_path), str(overrides_path), str(provider_path), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "update", "3"])
    assert killed.wait() == -signal.SIGKILL, "UPDATE did not SIGKILL after the third Panel PATCH"
    interrupted = lifecycle._load_state(fixture["state_path"])
    journal = interrupted["transaction_journal"]
    assert interrupted["status"] == "APPLYING"
    assert journal["operation"] == "APPLY"
    assert isinstance(journal["previous_lifecycle_state"], dict)
    assert journal["previous_lifecycle_state"]["status"] == "ACTIVE"
    assert len([
        item for item in journal["recovery_evidence"]
        if item["phase"] == "PATCH_INTENT"
    ]) == 3
    assert len([
        item for item in journal["recovery_evidence"]
        if item["phase"] == "PATCH_VERIFIED"
    ]) == 2
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["status"] == "ACTIVE", result
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    terminal = lifecycle._load_state(fixture["state_path"])
    assert terminal["status"] == "ACTIVE"
    assert terminal["templates"] == interrupted["transaction_journal"]["previous_lifecycle_state"]["templates"]
    assert "transaction_journal" not in terminal


# APPLY backup is created before journal publication and bound by raw SHA.
# A corrupted backup is a preflight UNKNOWN: preserve the lifecycle journal
# bytes and every Panel resource; do not enter compensation.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-backup-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply", "1"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL after its first PATCH"
    interrupted = lifecycle._load_state(state_path)
    journal = interrupted["transaction_journal"]
    backup_path = Path(journal["backup"])
    original_backup = backup_path.read_bytes()
    assert whitelist_api._raw_sha256(original_backup) == journal["backup_sha256"]
    backup_path.write_bytes(original_backup + b"\\ncorrupt-backup")
    backup_path.chmod(0o600)
    state_bytes = state_path.read_bytes()
    panel_bytes = panel_path.read_bytes()

    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("corrupt backup should be rejected before Panel inventory")
        ),
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"], preview
    recovery = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("corrupt backup should be rejected before Panel compensation")
        ),
    )
    assert recovery["status"] == "RECOVERY_REQUIRED", recovery
    assert recovery["panel_changed"] is False
    assert state_path.read_bytes() == state_bytes
    assert panel_path.read_bytes() == panel_bytes
    assert backup_path.read_bytes() == original_backup + b"\\ncorrupt-backup"
    evidence = Path(recovery["evidence_file"])
    assert evidence.is_file()
    assert json.loads(evidence.read_text(encoding="utf-8"))["classification"] == "UNKNOWN"


# Same parsed JSON with different whitespace/key order/newline is THIRD.
# Recovery must preserve these exact third-party bytes, leave Panel untouched,
# and refuse automatic compensation even though canonical JSON equality holds.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    sidecar_path = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    target = next(item for item in panel.templates.values()
                  if item["templateType"] == "XRAY_JSON")
    field = "templateJson"
    before_payload = {field: copy.deepcopy(target[field])}
    after_payload = {
        field: {"routing": {"rules": [{"owner": "client-whitelist-raw-test"}]}}
    }
    target[field] = copy.deepcopy(after_payload[field])
    sidecar_payload = {
        "schema_version": 1,
        "templates": {
            target["uuid"]: [{"tag": "proxy", "remark": "same semantic image"}],
        },
    }
    raw_before = (
        json.dumps(sidecar_payload, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    raw_after = json.dumps(
        sidecar_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    raw_third = (
        json.dumps(sidecar_payload, ensure_ascii=False, indent=4) + "\n\n"
    ).encode("utf-8")
    assert json.loads(raw_before) == json.loads(raw_after) == json.loads(raw_third)
    assert len({
        whitelist_api._raw_sha256(raw_before),
        whitelist_api._raw_sha256(raw_after),
        whitelist_api._raw_sha256(raw_third),
    }) == 3
    sidecar_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sidecar_path.parent.chmod(0o700)
    sidecar_path.write_bytes(raw_third)
    sidecar_path.chmod(0o600)

    record = lifecycle_record(target, field, before_payload, after_payload)
    resource = lifecycle._journal_resource(record, before_payload, after_payload)
    backup = write_apply_recovery_backup(
        root, record, sidecar_payload,
        sidecar_existed=True,
        sidecar_raw_bytes=raw_before,
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY",
        None,
        [resource],
        lifecycle._journal_sidecar(sidecar_payload, True, raw_before),
        sidecar_payload,
        True,
        backup=backup,
        sidecar_after_raw_bytes=raw_after,
        sidecar_file=sidecar_path,
    )
    state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "APPLYING",
        "created_at": lifecycle._now(),
        "updated_at": lifecycle._now(),
        "formats": ["xray"],
        "templates": [record],
        "baseline_sidecar": sidecar_payload,
        "baseline_sidecar_existed": True,
        "baseline_sidecar_raw_sha256": whitelist_api._raw_sha256(raw_before),
        "baseline_sidecar_raw_bytes_b64": base64.b64encode(raw_before).decode("ascii"),
        "managed_sidecar": sidecar_payload,
        "managed_sidecar_existed": True,
        "managed_sidecar_raw_sha256": whitelist_api._raw_sha256(raw_after),
        "managed_sidecar_raw_bytes_b64": base64.b64encode(raw_after).decode("ascii"),
        "transaction_journal": journal,
    }
    lifecycle._write_state(state_path, state)
    original_panel = copy.deepcopy(panel.templates)
    original_third_bytes = sidecar_path.read_bytes()
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"], preview
    sidecar_observation = next(
        item for item in preview["resources"]
        if item["resource"] == "singbox-sidecar"
    )
    assert sidecar_observation["classification"] == "THIRD", preview
    patch_count = len([call for call in panel.calls if call[0] == "PATCH"])
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert result["status"] == "RECOVERY_REQUIRED", result
    assert result["panel_changed"] is False
    assert sidecar_path.read_bytes() == original_third_bytes
    assert panel.templates == original_panel
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patch_count


# DISABLE recovery refuses a corrupt/mutated recovery backup before any
# Panel PATCH. The journal binds the private backup's exact raw SHA-256 and
# independently binds its template and sidecar before/after images.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api = api_state(root)
    panel = FakePanel()
    sidecar = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="DISABLE", sidecar_path=sidecar,
    )
    backup_path = Path(journal["backup"])
    original_backup_bytes = backup_path.read_bytes()
    assert whitelist_api._raw_sha256(original_backup_bytes) == journal["backup_sha256"]
    corrupt_backup_bytes = original_backup_bytes + b"\\noperator-corruption"
    backup_path.write_bytes(corrupt_backup_bytes)
    backup_path.chmod(0o600)
    original_state_bytes = state_path.read_bytes()
    panel_before = copy.deepcopy(panel.templates)
    patches_before = len([call for call in panel.calls if call[0] == "PATCH"])

    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api,
        sidecar_file=sidecar,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"], preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api,
        sidecar_file=sidecar,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert result["status"] == "RECOVERY_REQUIRED", result
    assert result["panel_changed"] is False
    assert state_path.read_bytes() == original_state_bytes
    assert backup_path.read_bytes() == corrupt_backup_bytes
    assert panel.templates == panel_before
    assert len([call for call in panel.calls if call[0] == "PATCH"]) == patches_before
    evidence_path = Path(result["evidence_file"])
    assert evidence_path.is_file()
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["classification"] == "UNKNOWN"


print("Client Whitelist crash-recovery contract tests passed.")

# P1 TOCTOU regression: a descriptor snapshot must not combine raw bytes
# and parsed JSON from different pathname generations.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    sidecar_path = root / "routing" / "sidecar.json"
    sidecar_path.parent.mkdir(mode=0o700)
    payload = {"schema_version": 1, "templates": {}}
    raw_a = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    raw_b = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sidecar_path.write_bytes(raw_a)
    sidecar_path.chmod(0o600)
    real_open = os.open
    path_open_count = {"value": 0}
    def replace_before_path_recheck(path, flags, *args, **kwargs):
        if Path(path) == sidecar_path:
            path_open_count["value"] += 1
            if path_open_count["value"] == 2:
                replacement = sidecar_path.with_suffix(".replacement")
                replacement.write_bytes(raw_b)
                replacement.chmod(0o600)
                os.replace(replacement, sidecar_path)
        return real_open(path, flags, *args, **kwargs)
    whitelist_api.os.open = replace_before_path_recheck
    try:
        try:
            whitelist_api._read_sidecar_snapshot(sidecar_path)
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError("path replacement during snapshot did not fail closed")
    finally:
        whitelist_api.os.open = real_open

# In-place content modification of the opened inode is rejected by pre/post
# fstat comparison; no digest/JSON hybrid is accepted.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    sidecar_path = root / "sidecar.json"
    raw_a = b'{"schema_version":1,"templates":{}}'
    raw_b = b'{ "schema_version": 1, "templates": {} }'
    sidecar_path.write_bytes(raw_a)
    sidecar_path.chmod(0o600)
    real_read = os.read
    changed = {"done": False}
    def mutate_open_inode(fd, size):
        result = real_read(fd, size)
        if result and not changed["done"]:
            changed["done"] = True
            with sidecar_path.open("wb") as stream:
                stream.write(raw_b)
                stream.flush()
                os.fsync(stream.fileno())
        return result
    whitelist_api.os.read = mutate_open_inode
    try:
        try:
            whitelist_api._read_sidecar_snapshot(sidecar_path)
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError("in-place modification during snapshot did not fail closed")
    finally:
        whitelist_api.os.read = real_read

# COMMIT_INTENT must revalidate after the initial inventory. A deterministic
# same-semantic/different-byte drift between preview and recovery is THIRD and
# must block ACTIVE/OFF terminalization without writing Sidecar bytes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    sidecar_path = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    target = next(item for item in panel.templates.values() if item["templateType"] == "XRAY_JSON")
    field = "templateJson"
    before_payload = {field: copy.deepcopy(target[field])}
    after_payload = {field: {"routing": {"rules": [{"owner": "toctou-test"}]}}}
    target[field] = copy.deepcopy(after_payload[field])
    sidecar_payload = {"schema_version": 1, "templates": {}}
    raw_before = (json.dumps(sidecar_payload, indent=2) + "\n").encode("utf-8")
    raw_after = json.dumps(sidecar_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sidecar_path.parent.mkdir(parents=True, mode=0o700)
    sidecar_path.parent.chmod(0o700)
    sidecar_path.write_bytes(raw_after)
    sidecar_path.chmod(0o600)
    record = lifecycle_record(target, field, before_payload, after_payload)
    resource = lifecycle._journal_resource(record, before_payload, after_payload)
    backup = write_apply_recovery_backup(root, record, sidecar_payload, sidecar_existed=True, sidecar_raw_bytes=raw_before)
    journal = lifecycle._build_transaction_journal("APPLY", None, [resource], lifecycle._journal_sidecar(sidecar_payload, True, raw_before), sidecar_payload, True, backup=backup, sidecar_after_raw_bytes=raw_after, sidecar_file=sidecar_path)
    state = {"schema_version": lifecycle.STATE_SCHEMA, "kind": lifecycle.STATE_KIND, "status": "APPLYING", "created_at": lifecycle._now(), "updated_at": lifecycle._now(), "formats": ["xray"], "templates": [record], "baseline_sidecar": sidecar_payload, "baseline_sidecar_existed": True, "baseline_sidecar_raw_sha256": whitelist_api._raw_sha256(raw_before), "baseline_sidecar_raw_bytes_b64": base64.b64encode(raw_before).decode("ascii"), "managed_sidecar": sidecar_payload, "managed_sidecar_existed": True, "managed_sidecar_raw_sha256": whitelist_api._raw_sha256(raw_after), "managed_sidecar_raw_bytes_b64": base64.b64encode(raw_after).decode("ascii"), "transaction_journal": journal}
    state["transaction_journal"]["phase"] = "COMMIT_INTENT"
    lifecycle._write_state(state_path, state)
    preview = lifecycle.preview_recovery(client_whitelist_state_file=api_path, sidecar_file=sidecar_path, state_file=state_path, template_api_call_fn=panel)
    assert preview["status"] == "READY", preview
    sidecar_path.write_bytes(raw_before)
    sidecar_path.chmod(0o600)
    result = lifecycle.recover_interrupted_lifecycle(confirmed=True, expected_state_sha256=preview["state_sha256"], expected_transaction_id=journal["transaction_id"], client_whitelist_state_file=api_path, sidecar_file=sidecar_path, state_file=state_path, template_api_call_fn=panel)
    assert result["status"] == "RECOVERY_REQUIRED", result
    assert lifecycle._load_state(state_path)["status"] == "RECOVERY_REQUIRED"
    assert sidecar_path.read_bytes() == raw_before


# Agent 8 adversarial additions. All fixtures are isolated under TemporaryDirectory.
# These complement the earlier path-replacement, open-inode mutation and APPLY
# COMMIT_INTENT stale-inventory cases above.
def _agent8_sidecar_fixture(root: Path, raw: bytes | None = None) -> Path:
    parent = root / "routing"
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent.chmod(0o700)
    target = parent / "sidecar.json"
    if raw is not None:
        target.write_bytes(raw)
        target.chmod(0o600)
    return target


# Adversarial 04: raw and semantic fingerprints are derived from the exact
# same byte sequence even when equivalent JSON has different serialization.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    payload = {"schema_version": 1, "templates": {}}
    raw_a = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    raw_b = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert raw_a != raw_b and json.loads(raw_a) == json.loads(raw_b)
    target = _agent8_sidecar_fixture(root, raw_a)
    snapshot = whitelist_api._read_sidecar_snapshot(target)
    assert snapshot["raw_bytes"] == raw_a
    assert snapshot["raw_sha256"] == hashlib.sha256(raw_a).hexdigest()
    assert snapshot["payload"] == json.loads(raw_a)
    assert snapshot["semantic_sha256"] == whitelist_api._sha256(json.loads(raw_a))
    assert snapshot["raw_sha256"] != hashlib.sha256(raw_b).hexdigest()


# Adversarial 05: pathname replacement after the first path identity check but
# during JSON parsing must be detected before the snapshot is returned.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    payload = {"schema_version": 1, "templates": {}}
    raw_a = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    raw_b = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    target = _agent8_sidecar_fixture(root, raw_a)
    real_loads = whitelist_api.json.loads
    changed = {"done": False}
    def replace_during_json_parse(data, *args, **kwargs):
        if not changed["done"]:
            replacement = target.with_suffix(".replacement")
            replacement.write_bytes(raw_b)
            replacement.chmod(0o600)
            os.replace(replacement, target)
            changed["done"] = True
        return real_loads(data, *args, **kwargs)
    whitelist_api.json.loads = replace_during_json_parse
    try:
        try:
            whitelist_api._read_sidecar_snapshot(target)
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError("path replacement during JSON parsing was not detected")
    finally:
        whitelist_api.json.loads = real_loads
    assert changed["done"] is True


# Adversarial 06: a genuinely missing Sidecar in a private directory is a
# valid ABSENT snapshot, not an I/O ambiguity.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = _agent8_sidecar_fixture(root)
    snapshot = whitelist_api._read_sidecar_snapshot(target)
    assert snapshot["exists"] is False
    assert snapshot["raw_bytes"] is None and snapshot["raw_sha256"] is None
    assert snapshot["payload"] == {"schema_version": 1, "templates": {}}


# Adversarial 07: absence in a non-private directory is not trusted. This
# reproduces the Agent 7 gap: the original missing-file branch skipped the
# parent ownership/mode invariant applied to existing Sidecars.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    parent = root / "routing"
    parent.mkdir(mode=0o700)
    parent.chmod(0o755)
    target = parent / "missing-sidecar.json"
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("missing Sidecar in a non-private parent was accepted")


# Adversarial 07b: a missing Sidecar is THIRD when the transaction
# requires a PRESENT before/after image. Absence is not silently normalized
# into an empty semantic Sidecar.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    target = _agent8_sidecar_fixture(root)
    expected_payload = {"schema_version": 1, "templates": {}}
    expected_raw = json.dumps(expected_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    expected = {
        "existed": True,
        "payload": expected_payload,
        "sha256": whitelist_api._sha256(expected_payload),
        "raw_sha256": whitelist_api._raw_sha256(expected_raw),
    }
    classification, error, _current_sha256 = lifecycle._classify_sidecar(target, expected, expected)
    assert classification == "THIRD", (classification, error)
    assert not target.exists()


# Adversarial 08: corrupt JSON fails closed.
with tempfile.TemporaryDirectory() as temp:
    target = _agent8_sidecar_fixture(Path(temp), b'{"schema_version": 1,')
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("corrupt Sidecar JSON was accepted")


# Adversarial 09: a symlink substituted for Sidecar is rejected.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    parent = root / "routing"
    parent.mkdir(mode=0o700)
    parent.chmod(0o700)
    outside = root / "outside.json"
    outside.write_bytes(b'{"schema_version":1,"templates":{}}')
    outside.chmod(0o600)
    target = parent / "sidecar.json"
    os.symlink(outside, target)
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("symlink Sidecar substitution was accepted")


# Adversarial 10: a hardlink substitution is rejected by the nlink invariant.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    raw = b'{"schema_version":1,"templates":{}}'
    target = _agent8_sidecar_fixture(root, raw)
    os.link(target, target.with_name("sidecar-hardlink.json"))
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("hardlinked Sidecar was accepted")


# Adversarial 11: permissive file mode is rejected.
with tempfile.TemporaryDirectory() as temp:
    target = _agent8_sidecar_fixture(Path(temp), b'{"schema_version":1,"templates":{}}')
    target.chmod(0o640)
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("Sidecar with mode 0640 was accepted")


# Adversarial 12: wrong file ownership is checked against the service identity.
# Use a stat-result proxy to simulate an owner mismatch without changing host files.
with tempfile.TemporaryDirectory() as temp:
    target = _agent8_sidecar_fixture(Path(temp), b'{"schema_version":1,"templates":{}}')
    real_fstat = os.fstat
    class _WrongOwnerStat:
        def __init__(self, wrapped):
            self._wrapped = wrapped
        def __getattr__(self, name):
            if name == "st_uid":
                return os.geteuid() + 1
            return getattr(self._wrapped, name)
    os.fstat = lambda fd: _WrongOwnerStat(real_fstat(fd))
    try:
        try:
            whitelist_api._read_sidecar_snapshot(target)
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError("Sidecar with a mismatched owner was accepted")
    finally:
        os.fstat = real_fstat


# Adversarial 13: directories and other non-regular objects are rejected.
with tempfile.TemporaryDirectory() as temp:
    parent = Path(temp) / "routing"
    parent.mkdir(mode=0o700)
    parent.chmod(0o700)
    target = parent / "sidecar-directory"
    target.mkdir(mode=0o700)
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("non-regular Sidecar object was accepted")


# Adversarial 14b: a FIFO replacement must fail closed without blocking
# the recovery process before the regular-file check can run.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    parent = root / "routing"
    parent.mkdir(mode=0o700)
    parent.chmod(0o700)
    target = parent / "sidecar-fifo"
    os.mkfifo(target, 0o600)
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("FIFO Sidecar object was accepted")


# Adversarial 14: duplicate JSON keys are ambiguous and fail closed.
with tempfile.TemporaryDirectory() as temp:
    raw = b'{"schema_version":1,"schema_version":1,"templates":{}}'
    target = _agent8_sidecar_fixture(Path(temp), raw)
    try:
        whitelist_api._read_sidecar_snapshot(target)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("Sidecar containing duplicate JSON keys was accepted")


# COMMIT_INTENT -> OFF: stale initial inventory is not allowed to authorize
# the terminal transition. A second recovery attempt must remain blocked and
# preserve the newly-created third-party bytes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    sidecar_path = _agent8_sidecar_fixture(root)
    state_path = root / "routing" / "lifecycle.json"
    _live, _before, _after, journal = write_interrupted_state(
        state_path, panel, operation="DISABLE", sidecar_path=sidecar_path,
    )
    interrupted = lifecycle._load_state(state_path)
    interrupted["transaction_journal"]["phase"] = "COMMIT_INTENT"
    lifecycle._write_state(state_path, interrupted)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview
    third_raw = b'{"schema_version":1,"templates":{"550e8400-e29b-41d4-a716-446655440000":[]}}'
    sidecar_path.write_bytes(third_raw)
    sidecar_path.chmod(0o600)
    panel_before = copy.deepcopy(panel.templates)
    blocked = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert blocked["status"] == "RECOVERY_REQUIRED", blocked
    assert lifecycle._load_state(state_path)["status"] == "RECOVERY_REQUIRED"
    assert sidecar_path.read_bytes() == third_raw
    assert panel.templates == panel_before
    blocked_state = lifecycle._load_state(state_path)
    repeated = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=blocked_state["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
        state_file=state_path, template_api_call_fn=panel,
    )
    assert repeated["status"] == "RECOVERY_REQUIRED", repeated
    assert sidecar_path.read_bytes() == third_raw
    assert panel.templates == panel_before


# Terminal-boundary proof for both APPLY -> ACTIVE and DISABLE -> OFF:
# a cooperative lifecycle writer is serialized by the shared state lock, but
# a privileged writer that ignores that lock can change Sidecar after the final
# snapshot and before the journal archive/state publication. The test records
# this residual race rather than falsely claiming absolute filesystem CAS.
for _terminal_operation, _expected_terminal in (("APPLY", "ACTIVE"), ("DISABLE", "OFF")):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api_path = api_state(root)
        panel = FakePanel()
        sidecar_path = _agent8_sidecar_fixture(root)
        state_path = root / "routing" / "lifecycle.json"
        _live, _before, _after, journal = write_interrupted_state(
            state_path, panel, operation=_terminal_operation, sidecar_path=sidecar_path,
        )
        interrupted = lifecycle._load_state(state_path)
        interrupted["transaction_journal"]["phase"] = "COMMIT_INTENT"
        lifecycle._write_state(state_path, interrupted)
        preview = lifecycle.preview_recovery(
            client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
            state_file=state_path, template_api_call_fn=panel,
        )
        assert preview["status"] == "READY", preview

        original_classify = lifecycle._classify_sidecar
        classify_calls = {"count": 0}
        third_raw = b'{"schema_version":1,"templates":{}}'
        def classify_then_replace(path, before, after):
            result = original_classify(path, before, after)
            classify_calls["count"] += 1
            # First call is inventory; second is fresh terminal revalidation.
            if classify_calls["count"] == 2:
                replacement = Path(path).with_suffix(".external")
                replacement.write_bytes(third_raw)
                replacement.chmod(0o600)
                os.replace(replacement, path)
            return result
        lifecycle._classify_sidecar = classify_then_replace
        try:
            result = lifecycle.recover_interrupted_lifecycle(
                confirmed=True, expected_state_sha256=preview["state_sha256"],
                expected_transaction_id=journal["transaction_id"],
                client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
                state_file=state_path, template_api_call_fn=panel,
            )
        finally:
            lifecycle._classify_sidecar = original_classify
        assert classify_calls["count"] == 2, classify_calls
        assert result["status"] == _expected_terminal, result
        assert sidecar_path.read_bytes() == third_raw
        assert lifecycle._load_state(state_path)["status"] == _expected_terminal

print("Agent 8 deterministic Sidecar adversarial additions passed.")


# Agent 9 — stable directory-inode lease adversarial proof.
# Two processes opening the same private directory inode must contend on the
# kernel flock even if the historical lock-file pathname is replaced.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "routing"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    legacy_lock = directory / ".client-whitelist-lifecycle.lock"
    legacy_lock.write_bytes(b"old lock file")
    legacy_lock.chmod(0o600)

    status_read, status_write = os.pipe()
    allow_read, allow_write = os.pipe()
    child_code = r"""
import fcntl
import os
import sys
from pathlib import Path
directory = Path(sys.argv[1])
status_fd = int(sys.argv[2])
allow_fd = int(sys.argv[3])
sidecar = directory / "sidecar.json"
flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
fd = os.open(directory, flags)
try:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.write(status_fd, b"B")
    else:
        os.write(status_fd, b"U")
        raise SystemExit(4)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.write(status_fd, b"A")
    if os.read(allow_fd, 1) != b"W":
        raise SystemExit(5)
    sidecar.write_bytes(b'{"schema_version":1,"templates":{}}')
    sidecar.chmod(0o600)
    os.write(status_fd, b"W")
finally:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
"""
    with whitelist_candidate.ordered_directory_lease((directory,)):
        child = subprocess.Popen(
            [sys.executable, "-c", child_code, str(directory), str(status_write), str(allow_read)],
            pass_fds=(status_write, allow_read),
            close_fds=True,
        )
        os.close(status_write)
        os.close(allow_read)
        assert os.read(status_read, 1) == b"B", "second process did not observe the held directory lease"
        replacement = directory / ".client-whitelist-lifecycle.lock.replacement"
        replacement.write_bytes(b"replacement lock file")
        replacement.chmod(0o600)
        os.replace(replacement, legacy_lock)
        assert legacy_lock.read_bytes() == b"replacement lock file"
    assert os.read(status_read, 1) == b"A", "second process did not acquire after directory lease release"
    os.write(allow_write, b"W")
    assert os.read(status_read, 1) == b"W"
    assert child.wait() == 0
    os.close(status_read)
    os.close(allow_write)
    assert (directory / "sidecar.json").read_bytes() == b'{"schema_version":1,"templates":{}}'


# Symlinked lock directories and directory replacement during acquisition
# fail closed before the protected operation starts.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    real_directory = root / "real-routing"
    real_directory.mkdir(mode=0o700)
    real_directory.chmod(0o700)
    alias = root / "routing-link"
    alias.symlink_to(real_directory, target_is_directory=True)
    try:
        with whitelist_candidate.ordered_directory_lease((alias,)):
            raise AssertionError("directory lease followed a symlink path")
    except whitelist_candidate.CandidateError:
        pass

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "routing"
    moved = root / "routing-moved"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    real_flock = whitelist_candidate.fcntl.flock
    changed = {"done": False}
    def replace_directory_after_kernel_lock(fd, operation):
        result = real_flock(fd, operation)
        if operation == whitelist_candidate.fcntl.LOCK_EX and not changed["done"]:
            directory.rename(moved)
            directory.mkdir(mode=0o700)
            directory.chmod(0o700)
            changed["done"] = True
        return result
    whitelist_candidate.fcntl.flock = replace_directory_after_kernel_lock
    try:
        try:
            with whitelist_candidate.ordered_directory_lease((directory,)):
                raise AssertionError("directory replacement was not rejected before lease body")
        except whitelist_candidate.CandidateError:
            pass
    finally:
        whitelist_candidate.fcntl.flock = real_flock
    assert changed["done"] is True


# The public lifecycle mutation entrypoints must all use the shared directory
# lease. The install wrapper delegates to the decorated enable_or_update path.
for _mutator in (
    lifecycle.recover_interrupted_lifecycle,
    lifecycle.reconcile_managed_state,
    lifecycle.enable_or_update,
    lifecycle.disable,
    lifecycle.preview_recovery,
):
    assert hasattr(_mutator, "__wrapped__"), _mutator.__name__


# A cooperating process attempting to publish a third Sidecar after the final
# recovery snapshot blocks on the same directory inode. ACTIVE/OFF is therefore
# persisted while the exact expected Sidecar image is still current. Once the
# lifecycle lease is released, the independent transaction is allowed to
# publish and subsequent ACTIVE preview identifies the new drift.
for _operation, _terminal in (("APPLY", "ACTIVE"), ("DISABLE", "OFF")):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api_path = api_state(root)
        panel = FakePanel()
        sidecar_path = root / "routing" / "sidecar.json"
        state_path = root / "routing" / "lifecycle.json"
        sidecar_path.parent.mkdir(mode=0o700)
        sidecar_path.parent.chmod(0o700)
        _live, _before, _after, journal = write_interrupted_state(
            state_path, panel, operation=_operation, sidecar_path=sidecar_path,
        )
        state = lifecycle._load_state(state_path)
        state["transaction_journal"]["phase"] = "COMMIT_INTENT"
        lifecycle._write_state(state_path, state)
        preview = lifecycle.preview_recovery(
            client_whitelist_state_file=api_path,
            sidecar_file=sidecar_path,
            state_file=state_path,
            template_api_call_fn=panel,
        )
        assert preview["status"] == "READY", preview

        status_read, status_write = os.pipe()
        allow_read, allow_write = os.pipe()
        third_raw = b'{"schema_version":1,"templates":{}}'
        child_code = r"""
import fcntl
import os
import sys
from pathlib import Path
directory = Path(sys.argv[1])
sidecar = Path(sys.argv[2])
third_raw = bytes.fromhex(sys.argv[3])
status_fd = int(sys.argv[4])
allow_fd = int(sys.argv[5])
fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
try:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.write(status_fd, b"B")
    else:
        os.write(status_fd, b"U")
        raise SystemExit(6)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.write(status_fd, b"A")
    if os.read(allow_fd, 1) != b"W":
        raise SystemExit(7)
    sidecar.write_bytes(third_raw)
    sidecar.chmod(0o600)
    os.write(status_fd, b"W")
finally:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
"""
        original_classify = lifecycle._classify_sidecar
        classify_calls = {"count": 0}
        child_holder = {"process": None}
        def classify_and_start_cooperating_writer(path, before, after):
            observation = original_classify(path, before, after)
            classify_calls["count"] += 1
            if classify_calls["count"] == 2:
                child_holder["process"] = subprocess.Popen(
                    [
                        sys.executable, "-c", child_code,
                        str(sidecar_path.parent), str(sidecar_path),
                        third_raw.hex(), str(status_write), str(allow_read),
                    ],
                    pass_fds=(status_write, allow_read),
                    close_fds=True,
                )
                assert os.read(status_read, 1) == b"B", (
                    "cooperating Sidecar writer did not block on the held lifecycle lease"
                )
            return observation
        lifecycle._classify_sidecar = classify_and_start_cooperating_writer
        try:
            result = lifecycle.recover_interrupted_lifecycle(
                confirmed=True,
                expected_state_sha256=preview["state_sha256"],
                expected_transaction_id=journal["transaction_id"],
                client_whitelist_state_file=api_path,
                sidecar_file=sidecar_path,
                state_file=state_path,
                template_api_call_fn=panel,
            )
        finally:
            lifecycle._classify_sidecar = original_classify
        os.close(status_write)
        os.close(allow_read)
        assert classify_calls["count"] == 2, classify_calls
        assert result["status"] == _terminal, result
        terminal_state = lifecycle._load_state(state_path)
        assert terminal_state["status"] == _terminal
        assert not sidecar_path.exists(), "Sidecar writer escaped the lease before terminal persistence"
        assert os.read(status_read, 1) == b"A", "cooperating writer did not acquire after commit"
        os.write(allow_write, b"W")
        assert os.read(status_read, 1) == b"W"
        child = child_holder["process"]
        assert child is not None and child.wait() == 0
        assert sidecar_path.read_bytes() == third_raw
        if _terminal == "ACTIVE":
            drift_preview = lifecycle.preview_disable(
                client_whitelist_state_file=api_path,
                sidecar_file=sidecar_path,
                state_file=state_path,
                template_api_call_fn=panel,
            )
            assert drift_preview["status"] == "CONFLICT", drift_preview
        else:
            assert lifecycle.status(state_path)["status"] == "OFF"
        os.close(status_read)
        os.close(allow_write)


print("Agent 9 directory-inode concurrency tests passed.")


# Device/inode lock ordering is independent of the order supplied by callers.
# A second process requests the same two directory inodes in reverse order and
# cannot enter until the first lease releases both.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state"
    sidecar_dir = root / "sidecar"
    state_dir.mkdir(mode=0o700)
    sidecar_dir.mkdir(mode=0o700)
    state_dir.chmod(0o700)
    sidecar_dir.chmod(0o700)
    status_read, status_write = os.pipe()
    allow_read, allow_write = os.pipe()
    start_read, start_write = os.pipe()
    child_code = r"""
import fcntl
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
first, second = Path(sys.argv[2]), Path(sys.argv[3])
status_fd, allow_fd, start_fd = map(int, sys.argv[4:7])
probe_fd = os.open(first, os.O_RDONLY | os.O_DIRECTORY)
if os.read(start_fd, 1) != b"G":
    raise SystemExit(10)
try:
    try:
        fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.write(status_fd, b"B")
    else:
        os.write(status_fd, b"U")
        raise SystemExit(9)
finally:
    os.close(probe_fd)
with ordered_directory_lease((first, second)):
    os.write(status_fd, b"A")
    if os.read(allow_fd, 1) != b"W":
        raise SystemExit(8)
"""
    child = subprocess.Popen(
        [
            sys.executable, "-c", child_code, str(ROOT / "lib"),
            str(sidecar_dir), str(state_dir), str(status_write), str(allow_read),
            str(start_read),
        ],
        pass_fds=(status_write, allow_read, start_read),
        close_fds=True,
    )
    os.close(status_write)
    os.close(allow_read)
    os.close(start_read)
    with whitelist_candidate.ordered_directory_lease((state_dir, sidecar_dir)):
        os.write(start_write, b"G")
        assert os.read(status_read, 1) == b"B", "second process did not block on first directory inode"
    assert os.read(status_read, 1) == b"A", "reverse-order process did not enter after release"
    os.write(allow_write, b"W")
    assert child.wait() == 0
    os.close(status_read)
    os.close(allow_write)
    os.close(start_write)


# Kernel directory flock is released by SIGKILL; no stale lock file or
# userspace cleanup is needed for the next process to acquire the same inode.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "routing"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    ready_read, ready_write = os.pipe()
    release_read, release_write = os.pipe()
    child_code = r"""
import fcntl
import os
import signal
import sys
from pathlib import Path
directory = Path(sys.argv[1])
ready_fd, release_fd = int(sys.argv[2]), int(sys.argv[3])
fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
fcntl.flock(fd, fcntl.LOCK_EX)
os.write(ready_fd, b"L")
os.read(release_fd, 1)
os._exit(0)
"""
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(directory), str(ready_write), str(release_read)],
        pass_fds=(ready_write, release_read),
        close_fds=True,
    )
    os.close(ready_write)
    os.close(release_read)
    assert os.read(ready_read, 1) == b"L", "child never acquired the directory kernel lock"
    child.kill()
    assert child.wait() == -signal.SIGKILL
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
    try:
        try:
            whitelist_candidate.fcntl.flock(
                fd, whitelist_candidate.fcntl.LOCK_EX | whitelist_candidate.fcntl.LOCK_NB
            )
        except BlockingIOError as exc:
            raise AssertionError("SIGKILL left a stale directory lock") from exc
    finally:
        whitelist_candidate.fcntl.flock(fd, whitelist_candidate.fcntl.LOCK_UN)
        os.close(fd)
        os.close(ready_read)
        os.close(release_write)


print("Agent 9 multi-directory ordering and SIGKILL lock-release tests passed.")


# Crash during terminal state persistence: APPLY temp JSON is complete/fsynced,
# but SIGKILL happens immediately before os.replace. Durable COMMIT_INTENT and
# the journal archive remain authoritative; a fresh interpreter finalizes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-during-terminal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-during-active-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL inside ACTIVE state persistence"
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING"
    assert interrupted["transaction_journal"]["phase"] == "COMMIT_INTENT"
    archives = list(Path(str(state_path) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    terminal_temps = list(state_path.parent.glob("." + state_path.name + ".*"))
    assert terminal_temps, "terminal ACTIVE temp file was not preserved after SIGKILL"
    assert any(json.loads(path.read_text(encoding="utf-8"))["status"] == "ACTIVE" for path in terminal_temps)
    backup_path = Path(interrupted["transaction_journal"]["backup"])
    assert backup_path.is_file()
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "ACTIVE"
    assert lifecycle._load_state(state_path)["status"] == "ACTIVE"
    assert backup_path.is_file()


# Crash during terminal state persistence: DISABLE temp OFF JSON is complete
# but has not replaced DISABLING/COMMIT_INTENT. Fresh-process recovery must
# finalize OFF and preserve its backup rather than infer an uncommitted state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-during-terminal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-during-off-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL inside OFF state persistence"
    interrupted = lifecycle._load_state(fixture["state_path"])
    assert interrupted["status"] == "DISABLING"
    assert interrupted["transaction_journal"]["phase"] == "COMMIT_INTENT"
    archives = list(Path(str(fixture["state_path"]) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    terminal_temps = list(fixture["state_path"].parent.glob("." + fixture["state_path"].name + ".*"))
    assert terminal_temps, "terminal OFF temp file was not preserved after SIGKILL"
    assert any(json.loads(path.read_text(encoding="utf-8"))["status"] == "OFF" for path in terminal_temps)
    backup_path = Path(interrupted["transaction_journal"]["backup"])
    assert backup_path.is_file()
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0
    assert json.loads(result_path.read_text(encoding="utf-8"))["status"] == "OFF"
    assert lifecycle._load_state(fixture["state_path"])["status"] == "OFF"
    assert backup_path.is_file()


# Crash immediately after durable ACTIVE state persistence but before public
# result/cleanup. The terminal checkpoint and archived evidence remain valid;
# no interrupted transaction is advertised after restart.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-after-terminal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(api_path), str(state_path), str(panel_path), str(sidecar_path),
        str(backup_dir), str(artifact_path), str(overrides_path), str(provider_path),
        str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-after-active-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL after durable ACTIVE state"
    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal
    archives = list(Path(str(state_path) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    journal = json.loads(archives[0].read_text(encoding="utf-8"))
    backup_path = Path(journal["backup"])
    assert backup_path.is_file()
    assert json.loads(panel_path.read_text(encoding="utf-8")) != panel.templates
    assert lifecycle.preview_recovery(
        client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("durable ACTIVE checkpoint must not attempt recovery inventory")
        ),
    )["status"] == "NOT_REQUIRED"


# Crash immediately after durable OFF state persistence but before public
# result/cleanup. OFF is terminal, the archived journal and backup remain,
# and the recovered Panel file contains the exact original pre-enable values.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=False)
    result_path = root / "disable-after-terminal-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-after-off-state", "0"])
    assert killed.wait() == -signal.SIGKILL, "DISABLE did not SIGKILL after durable OFF state"
    terminal = lifecycle._load_state(fixture["state_path"])
    assert terminal["status"] == "OFF" and "transaction_journal" not in terminal
    archives = list(Path(str(fixture["state_path"]) + ".transactions").glob("*.json"))
    assert archives and json.loads(archives[0].read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    journal = json.loads(archives[0].read_text(encoding="utf-8"))
    backup_path = Path(journal["backup"])
    assert backup_path.is_file()
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["original_panel"]
    assert lifecycle.preview_recovery(
        client_whitelist_state_file=fixture["api_path"], sidecar_file=fixture["sidecar_path"],
        state_file=fixture["state_path"],
        template_api_call_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("durable OFF checkpoint must not attempt recovery inventory")
        ),
    )["status"] == "NOT_REQUIRED"

print("Agent 9 terminal-state persistence SIGKILL tests passed.")


# File-operation race matrix: while the terminal writer holds the directory
# inode lease, a second process cannot perform an in-place truncate/write,
# atomic rename, unlink/recreate or symlink substitution. Every operation is
# released only after the parent has left the lease.
for _sidecar_operation in ("in_place", "atomic_rename", "unlink_recreate", "symlink"):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        directory = root / "routing"
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)
        sidecar_path = directory / "sidecar.json"
        outside_path = root / "outside.json"
        original_raw = b'{"schema_version":1,"templates":{"owner":"expected"}}'
        third_raw = b'{"schema_version":1,"templates":{"owner":"third-party"}}'
        sidecar_path.write_bytes(original_raw)
        sidecar_path.chmod(0o600)
        outside_path.write_bytes(third_raw)
        outside_path.chmod(0o600)
        original_identity = sidecar_path.stat()
        status_read, status_write = os.pipe()
        allow_read, allow_write = os.pipe()
        child_code = r"""
import fcntl
import os
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
directory = Path(sys.argv[2])
sidecar = Path(sys.argv[3])
outside = Path(sys.argv[4])
mode = sys.argv[5]
third_raw = bytes.fromhex(sys.argv[6])
status_fd = int(sys.argv[7])
allow_fd = int(sys.argv[8])
fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
try:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.write(status_fd, b"B")
    else:
        os.write(status_fd, b"U")
        raise SystemExit(10)
finally:
    os.close(fd)
with ordered_directory_lease((directory,)):
    os.write(status_fd, b"A")
    if os.read(allow_fd, 1) != b"W":
        raise SystemExit(11)
    if mode == "in_place":
        with sidecar.open("wb") as stream:
            stream.write(third_raw)
            stream.flush()
            os.fsync(stream.fileno())
    elif mode == "atomic_rename":
        staged = directory / ".sidecar-staged"
        staged.write_bytes(third_raw)
        staged.chmod(0o600)
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(staged, sidecar)
    elif mode == "unlink_recreate":
        sidecar.unlink()
        sidecar.write_bytes(third_raw)
        sidecar.chmod(0o600)
    elif mode == "symlink":
        sidecar.unlink()
        os.symlink(outside, sidecar)
    else:
        raise AssertionError(mode)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    os.write(status_fd, b"D")
"""
        with whitelist_candidate.ordered_directory_lease((directory,)):
            child = subprocess.Popen(
                [
                    sys.executable, "-c", child_code, str(ROOT / "lib"),
                    str(directory), str(sidecar_path), str(outside_path),
                    _sidecar_operation, third_raw.hex(), str(status_write), str(allow_read),
                ],
                pass_fds=(status_write, allow_read),
                close_fds=True,
            )
            os.close(status_write)
            os.close(allow_read)
            assert os.read(status_read, 1) == b"B", (
                f"{_sidecar_operation} writer did not block on the held directory inode"
            )
            assert not sidecar_path.is_symlink()
            assert sidecar_path.read_bytes() == original_raw
            now = sidecar_path.stat()
            assert (now.st_dev, now.st_ino) == (
                original_identity.st_dev, original_identity.st_ino
            ), f"{_sidecar_operation} changed Sidecar before the lease ended"
        assert os.read(status_read, 1) == b"A", (
            f"{_sidecar_operation} writer did not acquire after directory lease release"
        )
        os.write(allow_write, b"W")
        assert os.read(status_read, 1) == b"D"
        assert child.wait() == 0
        if _sidecar_operation == "symlink":
            assert sidecar_path.is_symlink()
            try:
                whitelist_api._read_sidecar_snapshot(sidecar_path)
            except whitelist_api.WhitelistAPIError:
                pass
            else:
                raise AssertionError("post-lease symlink substitution was accepted")
        else:
            assert sidecar_path.read_bytes() == third_raw
        os.close(status_read)
        os.close(allow_write)


print("Agent 9 Sidecar in-place/rename/unlink/symlink race matrix passed.")


# Trust-boundary demonstration: a same-service-UID process that deliberately
# bypasses the supported lifecycle API and ignores flock can still mutate a
# private directory while another process holds its advisory directory lease.
# This is an explicit excluded principal, not a supported-writer guarantee.
# The terminal recovery therefore must not be described as root-proof.
for _operation, _terminal in (("APPLY", "ACTIVE"), ("DISABLE", "OFF")):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        api_path = api_state(root)
        panel = FakePanel()
        sidecar_path = root / "routing" / "sidecar.json"
        state_path = root / "routing" / "lifecycle.json"
        sidecar_path.parent.mkdir(mode=0o700)
        sidecar_path.parent.chmod(0o700)
        _live, _before, _after, journal = write_interrupted_state(
            state_path, panel, operation=_operation, sidecar_path=sidecar_path,
        )
        state = lifecycle._load_state(state_path)
        state["transaction_journal"]["phase"] = "COMMIT_INTENT"
        lifecycle._write_state(state_path, state)
        preview = lifecycle.preview_recovery(
            client_whitelist_state_file=api_path, sidecar_file=sidecar_path,
            state_file=state_path, template_api_call_fn=panel,
        )
        assert preview["status"] == "READY", preview

        third_raw = b'{"schema_version":1,"templates":{"outside-lock":"same-uid-bypass"}}'
        writer_code = r"""
import os
import sys
from pathlib import Path
sidecar = Path(sys.argv[1])
raw = bytes.fromhex(sys.argv[2])
with sidecar.open("wb") as stream:
    stream.write(raw)
    stream.flush()
    os.fsync(stream.fileno())
sidecar.chmod(0o600)
directory_fd = os.open(sidecar.parent, os.O_RDONLY | os.O_DIRECTORY)
try:
    os.fsync(directory_fd)
finally:
    os.close(directory_fd)
"""
        original_classify = lifecycle._classify_sidecar
        classify_calls = {"count": 0}
        def classify_then_run_noncooperating_writer(path, before, after):
            result = original_classify(path, before, after)
            classify_calls["count"] += 1
            if classify_calls["count"] == 2:
                completed = subprocess.run(
                    [sys.executable, "-c", writer_code, str(path), third_raw.hex()],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                assert completed.returncode == 0, completed.stderr
            return result
        lifecycle._classify_sidecar = classify_then_run_noncooperating_writer
        try:
            result = lifecycle.recover_interrupted_lifecycle(
                confirmed=True,
                expected_state_sha256=preview["state_sha256"],
                expected_transaction_id=journal["transaction_id"],
                client_whitelist_state_file=api_path,
                sidecar_file=sidecar_path,
                state_file=state_path,
                template_api_call_fn=panel,
            )
        finally:
            lifecycle._classify_sidecar = original_classify
        assert classify_calls["count"] == 2
        # The writer intentionally ignores flock. The test records the
        # documented exception in the trust model rather than calling it PASS.
        assert result["status"] == _terminal, result
        assert lifecycle._load_state(state_path)["status"] == _terminal
        assert sidecar_path.read_bytes() == third_raw
        archives = list(Path(str(state_path) + ".transactions").glob("*.json"))
        assert archives
        archive = json.loads(archives[-1].read_text(encoding="utf-8"))
        assert archive["transaction_id"] == journal["transaction_id"]
        assert archive["phase"] == "COMMITTED"

print("Agent 9 same-UID lock-bypass trust-boundary demonstration passed.")


# Crash after the exact Sidecar candidate temp inode has been written and
# fsynced, but before renameat2 publishes it. A fresh interpreter must recover
# from the durable APPLY journal, compensate the already-patched Panel
# resources, preserve the original ABSENT Sidecar state and retain the orphan
# stage as evidence rather than treating it as the live Sidecar.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    original_panel = copy.deepcopy(panel.templates)
    panel_path = root / "routing" / "fake-panel.json"
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    result_path = root / "apply-sidecar-stage-recovery-result.json"
    child_args = [
        sys.executable, "-c", persistent_transaction_child.replace(
            'if mode == "apply-sidecar-publish-kill":',
            "if mode == \"apply-sidecar-stage-kill\":\n        next_sidecar = {\n            \"schema_version\": 1,\n            \"templates\": {\n                operations[0].target.uuid: [{\"tag\": \"server-deployment:fixture\", \"remark\": \"stage-crash\"}]\n            },\n        }\n        real_renameat2_at = api._renameat2_at\n        def kill_before_sidecar_publish(directory_fd, source, destination, flags):\n            if flags == 1 and destination == sidecar_path.name:\n                stage_path = sidecar_path.parent / source\n                assert stage_path.is_file()\n                marker_path = state_path.parent / \"sidecar-stage-ready\"\n                marker_fd = os.open(marker_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n                try:\n                    os.write(marker_fd, os.fsencode(stage_path))\n                    os.fsync(marker_fd)\n                finally:\n                    os.close(marker_fd)\n                os.kill(os.getpid(), signal.SIGKILL)\n            return real_renameat2_at(directory_fd, source, destination, flags)\n        api._renameat2_at = kill_before_sidecar_publish\n    elif mode == \"apply-sidecar-publish-kill\":"
        ), str(ROOT / "lib"), str(api_path), str(state_path), str(panel_path),
        str(sidecar_path), str(backup_dir), str(artifact_path), str(overrides_path),
        str(provider_path), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "apply-sidecar-stage-kill", "0"])
    assert killed.wait() == -signal.SIGKILL, "APPLY did not SIGKILL before Sidecar publication"
    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING"
    journal = interrupted["transaction_journal"]
    assert journal["operation"] == "APPLY"
    assert not sidecar_path.exists(), "Sidecar became visible before renameat2 publication"
    marker_path = state_path.parent / "sidecar-stage-ready"
    assert marker_path.is_file(), "child did not prove the pre-publication stage boundary"
    stage_path = Path(marker_path.read_text(encoding="utf-8"))
    assert stage_path.is_file() and not stage_path.is_symlink()
    assert stage_path.stat().st_mode & 0o777 == 0o600
    expected_stage = base64.b64decode(
        journal["sidecar_after"]["raw_bytes_b64"], validate=True
    )
    assert stage_path.read_bytes() == expected_stage
    disk_panel = json.loads(panel_path.read_text(encoding="utf-8"))
    for resource in journal["resources"]:
        assert disk_panel[resource["uuid"]][resource["field"]] == resource["after_payload"][resource["field"]]
    backup_path = Path(journal["backup"])
    assert backup_path.is_file()
    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait() == 0, "fresh-process recovery failed after pre-publication SIGKILL"
    recovered = json.loads(result_path.read_text(encoding="utf-8"))
    assert recovered["status"] == "OFF", recovered
    assert json.loads(panel_path.read_text(encoding="utf-8")) == original_panel
    assert not sidecar_path.exists(), "recovery published or retained the uncommitted Sidecar"
    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "OFF" and "transaction_journal" not in terminal
    archives = list(Path(str(state_path) + ".transactions").glob("*.json"))
    assert archives, "terminal recovery archive was not retained"
    assert backup_path.is_file(), "recovery backup was deleted before acceptance"
    # The unlinked temp is not silently removed by recovery; it remains a
    # recognizable, exact candidate stage for later operator-controlled cleanup.
    assert stage_path.is_file() and stage_path.read_bytes() == expected_stage

print("Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed.")


# Agent 11 / C-09: two independent lifecycle state paths cannot address one
# Sidecar resource, even while the Sidecar parent is absent. The process that
# wins the stable resource lease binds the registry; the second process is
# rejected before its decorated lifecycle body (the Panel-mutation point).
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_a = root / "state-a"
    state_b = root / "state-b"
    state_a.mkdir(mode=0o700)
    state_b.mkdir(mode=0o700)
    state_a.chmod(0o700)
    state_b.chmod(0o700)
    sidecar_path = root / "not-created-yet" / "sidecar.json"
    assert not sidecar_path.parent.exists()

    mutation_log = root / "panel-mutations.log"
    a_ready_read, a_ready_write = os.pipe()
    a_release_read, a_release_write = os.pipe()
    b_attempt_read, b_attempt_write = os.pipe()
    result_b = root / "process-b-result.txt"

    process_a_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker = map(Path, sys.argv[2:5])
ready_fd, release_fd = map(int, sys.argv[5:7])
@life._serialized_lifecycle
def operation(state_file, sidecar_file):
    with marker.open("ab") as output:
        output.write(b"A:panel-mutation\n")
        output.flush()
        os.fsync(output.fileno())
    os.write(ready_fd, b"R")
    if os.read(release_fd, 1) != b"X":
        raise SystemExit(51)
operation(state, sidecar)
"""
    process_b_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker, result = map(Path, sys.argv[2:6])
attempt_fd = int(sys.argv[6])
os.write(attempt_fd, b"T")
@life._serialized_lifecycle
def operation(state_file, sidecar_file):
    with marker.open("ab") as output:
        output.write(b"B:panel-mutation\n")
        output.flush()
        os.fsync(output.fileno())
try:
    operation(state, sidecar)
except life.ClientWhitelistLifecycleError as exc:
    result.write_text(str(exc), encoding="utf-8")
else:
    raise SystemExit(52)
"""
    process_a = subprocess.Popen(
        [
            sys.executable, "-c", process_a_code, str(ROOT / "lib"),
            str(state_a / "lifecycle.json"), str(sidecar_path), str(mutation_log),
            str(a_ready_write), str(a_release_read),
        ],
        pass_fds=(a_ready_write, a_release_read),
        close_fds=True,
    )
    os.close(a_ready_write)
    os.close(a_release_read)
    assert os.read(a_ready_read, 1) == b"R", "process A did not enter the protected lifecycle body"

    process_b = subprocess.Popen(
        [
            sys.executable, "-c", process_b_code, str(ROOT / "lib"),
            str(state_b / "lifecycle.json"), str(sidecar_path), str(mutation_log),
            str(result_b), str(b_attempt_write),
        ],
        pass_fds=(b_attempt_write,),
        close_fds=True,
    )
    os.close(b_attempt_write)
    assert os.read(b_attempt_read, 1) == b"T", "process B did not reach its lifecycle attempt"
    os.write(a_release_write, b"X")
    assert process_a.wait(timeout=15) == 0, "process A failed while releasing the resource lease"
    assert process_b.wait(timeout=15) == 0, "process B was not rejected by the resource identity registry"
    os.close(a_ready_read)
    os.close(a_release_write)
    os.close(b_attempt_read)

    assert mutation_log.read_bytes() == b"A:panel-mutation\n", (
        "process B reached the Panel-mutation point with a different state path"
    )
    assert result_b.is_file()
    rejection_reason = result_b.read_text(encoding="utf-8")
    assert rejection_reason and (
        "already bound to a different canonical lifecycle state_file" in rejection_reason
        or "conflicts with the canonical resource identity" in rejection_reason
    ), rejection_reason
    assert not sidecar_path.parent.exists(), "a rejected competing process created the absent Sidecar parent"

    canonical_sidecar = Path(os.path.abspath(os.path.normpath(os.fspath(sidecar_path))))
    lock_directory, resource_sha256, anchor_path = (
        lifecycle._sidecar_resource_lock_directory(canonical_sidecar)
    )
    registry = lock_directory / "resource-identity.json"
    identity = lifecycle._read_sidecar_resource_identity(registry)
    assert identity["sidecar_path"] == str(canonical_sidecar)
    assert identity["state_file"] == str((state_a / "lifecycle.json").absolute())
    assert identity["resource_sha256"] == resource_sha256
    assert resource_sha256 == hashlib.sha256(os.fsencode(str(canonical_sidecar))).hexdigest()
    assert anchor_path == root

    # Create the previously absent Sidecar parent after the first lifecycle
    # transaction. The per-resource lock-directory identity must remain exactly
    # the same, and the same canonical state_file must continue to be accepted.
    lock_directory_before_parent = lock_directory
    lock_info_before_parent = lock_directory_before_parent.stat(follow_symlinks=False)
    lock_identity_before_parent = (
        lock_info_before_parent.st_dev,
        lock_info_before_parent.st_ino,
    )
    sidecar_path.parent.mkdir(mode=0o700)
    sidecar_path.parent.chmod(0o700)
    lock_directory_after_parent, hash_after_parent, anchor_after_parent = (
        lifecycle._sidecar_resource_lock_directory(canonical_sidecar)
    )
    lock_info_after_parent = lock_directory_after_parent.stat(follow_symlinks=False)
    lock_identity_after_parent = (
        lock_info_after_parent.st_dev,
        lock_info_after_parent.st_ino,
    )
    assert lock_directory_after_parent == lock_directory_before_parent
    assert lock_identity_after_parent == lock_identity_before_parent
    assert hash_after_parent == resource_sha256
    assert anchor_after_parent == sidecar_path.parent

    @lifecycle._serialized_lifecycle
    def repeat_same_state_after_parent_creation(*, state_file, sidecar_file):
        with mutation_log.open("ab") as output:
            output.write(b"A-after-parent-created\n")
            output.flush()
            os.fsync(output.fileno())

    repeat_same_state_after_parent_creation(
        state_file=state_a / "lifecycle.json",
        sidecar_file=sidecar_path,
    )
    assert mutation_log.read_bytes() == (
        b"A:panel-mutation\nA-after-parent-created\n"
    )
    assert sidecar_path.parent.is_dir()

print("Agent 11 A10-01 stable Sidecar identity across parent creation / distinct-state-path regression passed.")


# Agent 11 / C-11: fork is prohibited while a directory-inode lease is held.
# The at-fork child hook exits before user code can continue with inherited
# descriptors. A third process remains excluded while the parent owns the
# lease, then acquires it normally after the parent closes its descriptors.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    directory = root / "routing"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    marker = root / "fork-child-continued"

    ready_read, ready_write = os.pipe()
    status_read, status_write = os.pipe()
    command_read, command_write = os.pipe()
    third_code = r"""
import fcntl, os, sys
from pathlib import Path
directory = Path(sys.argv[1])
ready_fd, status_fd, command_fd = map(int, sys.argv[2:5])
fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
os.write(ready_fd, b"R")
if os.read(command_fd, 1) != b"T":
    raise SystemExit(61)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    os.write(status_fd, b"B")
else:
    os.write(status_fd, b"U")
    raise SystemExit(62)
if os.read(command_fd, 1) != b"A":
    raise SystemExit(63)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    os.write(status_fd, b"S")
    raise SystemExit(64)
else:
    os.write(status_fd, b"L")
    fcntl.flock(fd, fcntl.LOCK_UN)
os.close(fd)
"""
    third = subprocess.Popen(
        [
            sys.executable, "-c", third_code, str(directory),
            str(ready_write), str(status_write), str(command_read),
        ],
        pass_fds=(ready_write, status_write, command_read),
        close_fds=True,
    )
    os.close(ready_write)
    os.close(status_write)
    os.close(command_read)
    assert os.read(ready_read, 1) == b"R", "third process did not prepare its lock probe"

    with whitelist_candidate.ordered_directory_lease((directory,)):
        child_pid = os.fork()
        if child_pid == 0:
            # This must be unreachable: the registered child hook calls
            # os._exit(125) before os.fork() returns to this branch.
            marker.write_text("fork child continued", encoding="utf-8")
            os._exit(91)
        waited_pid, child_status = os.waitpid(child_pid, 0)
        assert waited_pid == child_pid
        assert os.WIFEXITED(child_status)
        assert os.WEXITSTATUS(child_status) == whitelist_candidate._FORK_DURING_LEASE_EXIT_CODE
        assert not marker.exists(), "fork child continued into the inherited lifecycle context"

        os.write(command_write, b"T")
        assert os.read(status_read, 1) == b"B", (
            "third process acquired the directory while the parent still held its lease"
        )

    # The parent has now closed its lease-owned descriptors. The third process
    # retries on the same descriptor and must acquire the lock.
    os.write(command_write, b"A")
    assert os.read(status_read, 1) == b"L", (
        "third process could not acquire the directory after parent lease cleanup"
    )
    assert third.wait(timeout=15) == 0
    os.close(ready_read)
    os.close(status_read)
    os.close(command_write)

print("Agent 11 A10-02 fork-prohibition / inherited-descriptor regression passed.")


# Claude R7c supplemental: after the fork hook rejects the inherited child,
# killing the parent must release its remaining lease. A third process probes
# the same directory on a descriptor opened before parent death.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    directory = root / "routing"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    marker = root / "child-must-not-continue"

    holder_ready_read, holder_ready_write = os.pipe()
    holder_wait_read, holder_wait_write = os.pipe()
    probe_attempt_read, probe_attempt_write = os.pipe()
    probe_command_read, probe_command_write = os.pipe()
    probe_status_read, probe_status_write = os.pipe()

    holder_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease, _FORK_DURING_LEASE_EXIT_CODE
directory = Path(sys.argv[2])
ready_fd, wait_fd = map(int, sys.argv[3:5])
with ordered_directory_lease((directory,)):
    child = os.fork()
    if child == 0:
        Path(sys.argv[5]).write_text("continued", encoding="utf-8")
        os._exit(91)
    waited, status = os.waitpid(child, 0)
    assert waited == child
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == _FORK_DURING_LEASE_EXIT_CODE
    os.write(ready_fd, b"H")
    if os.read(wait_fd, 1) != b"X":
        raise SystemExit(101)
"""
    probe_code = r"""
import fcntl, os, sys
from pathlib import Path
directory = Path(sys.argv[1])
attempt_fd, command_fd, status_fd = map(int, sys.argv[2:5])
fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
os.write(attempt_fd, b"T")
if os.read(command_fd, 1) != b"G":
    raise SystemExit(102)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    os.write(status_fd, b"B")
else:
    os.write(status_fd, b"U")
    raise SystemExit(103)
if os.read(command_fd, 1) != b"R":
    raise SystemExit(104)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    os.write(status_fd, b"S")
    raise SystemExit(105)
else:
    os.write(status_fd, b"L")
    fcntl.flock(fd, fcntl.LOCK_UN)
os.close(fd)
"""
    holder = subprocess.Popen(
        [
            sys.executable, "-c", holder_code, str(ROOT / "lib"), str(directory),
            str(holder_ready_write), str(holder_wait_read), str(marker),
        ],
        pass_fds=(holder_ready_write, holder_wait_read),
        close_fds=True,
    )
    os.close(holder_ready_write)
    os.close(holder_wait_read)
    assert os.read(holder_ready_read, 1) == b"H", "holder did not reject its fork child under lease"

    probe = subprocess.Popen(
        [
            sys.executable, "-c", probe_code, str(directory),
            str(probe_attempt_write), str(probe_command_read), str(probe_status_write),
        ],
        pass_fds=(probe_attempt_write, probe_command_read, probe_status_write),
        close_fds=True,
    )
    os.close(probe_attempt_write)
    os.close(probe_command_read)
    os.close(probe_status_write)
    assert os.read(probe_attempt_read, 1) == b"T"
    os.write(probe_command_write, b"G")
    assert os.read(probe_status_read, 1) == b"B", (
        "third process entered before the lease-owning parent was killed"
    )
    assert not marker.exists(), "rejected fork child continued its critical section"
    os.kill(holder.pid, signal.SIGKILL)
    assert holder.wait(timeout=15) == -signal.SIGKILL
    os.write(probe_command_write, b"R")
    assert os.read(probe_status_read, 1) == b"L", (
        "third process could not acquire after SIGKILL closed the parent's lease descriptors"
    )
    assert probe.wait(timeout=15) == 0
    for fd in (
        holder_ready_read, holder_wait_write, probe_attempt_read,
        probe_command_write, probe_status_read,
    ):
        os.close(fd)
print("Claude R7c parent SIGKILL after enforced child fork rejection releases the lease.")


# A10-02 PID ownership: a Python fork performed while no lease is active is
# allowed, the child hook resets the module owner PID, and the child can then
# acquire/release a new lease. A stale PID guard independently fails closed.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    directory = root / "routing"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    marker = root / "child-acquired-after-idle-fork"
    child_pid = os.fork()
    if child_pid == 0:
        try:
            assert whitelist_candidate._LEASE_PROCESS_PID == os.getpid()
            with whitelist_candidate.ordered_directory_lease((directory,)):
                marker.write_text("acquired", encoding="utf-8")
        except BaseException:
            os._exit(111)
        os._exit(0)
    waited, status = os.waitpid(child_pid, 0)
    assert waited == child_pid and os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    assert marker.read_text(encoding="utf-8") == "acquired"

    original_owner_pid = whitelist_candidate._LEASE_PROCESS_PID
    whitelist_candidate._LEASE_PROCESS_PID = os.getpid() + 1
    try:
        try:
            with whitelist_candidate.ordered_directory_lease((directory,)):
                raise AssertionError("lease entered with inherited/non-owner PID state")
        except whitelist_candidate.CandidateError as exc:
            assert "inherited by a different PID" in str(exc)
        else:
            raise AssertionError("PID mismatch was not rejected fail-closed")
    finally:
        whitelist_candidate._LEASE_PROCESS_PID = original_owner_pid
print("Agent 11 A10-02 idle-fork PID reset and inherited-PID fail-closed guard passed.")




# Agent 11 / C-08: partial multi-directory acquisition failure closes every
# descriptor and releases every earlier lock. A fresh process must acquire the
# same complete ordered set after the injected second-flock failure.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    first = root / "state"
    second = root / "sidecar"
    first.mkdir(mode=0o700)
    second.mkdir(mode=0o700)
    first.chmod(0o700)
    second.chmod(0o700)

    real_open = whitelist_candidate.os.open
    real_flock = whitelist_candidate.fcntl.flock
    opened_descriptors = []
    flock_attempts = {"exclusive": 0}

    def tracked_open(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        if flags & getattr(os, "O_DIRECTORY", 0):
            opened_descriptors.append(descriptor)
        return descriptor

    def fail_second_exclusive_flock(descriptor, operation):
        if operation & whitelist_candidate.fcntl.LOCK_EX:
            flock_attempts["exclusive"] += 1
            if flock_attempts["exclusive"] == 2:
                raise OSError(5, "injected second-directory flock failure")
        return real_flock(descriptor, operation)

    whitelist_candidate.os.open = tracked_open
    whitelist_candidate.fcntl.flock = fail_second_exclusive_flock
    try:
        try:
            with whitelist_candidate.ordered_directory_lease((first, second)):
                raise AssertionError("lease body ran after injected partial-acquisition failure")
        except whitelist_candidate.CandidateError:
            pass
        else:
            raise AssertionError("partial multi-directory acquisition failure was not propagated")
    finally:
        whitelist_candidate.os.open = real_open
        whitelist_candidate.fcntl.flock = real_flock

    assert flock_attempts["exclusive"] == 2, flock_attempts
    assert len(opened_descriptors) == 2, opened_descriptors
    for descriptor in opened_descriptors:
        try:
            os.fstat(descriptor)
        except OSError:
            continue
        raise AssertionError(f"directory descriptor {descriptor} leaked after partial acquisition")

    marker = root / "reacquired-after-fault"
    child_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
first, second, marker = map(Path, sys.argv[2:5])
with ordered_directory_lease((second, first)):
    marker.write_text("acquired", encoding="utf-8")
"""
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(ROOT / "lib"), str(first), str(second), str(marker)],
        close_fds=True,
    )
    try:
        assert child.wait(timeout=15) == 0, "fresh process could not acquire after partial failure"
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        raise AssertionError("partial acquisition failure left a lock held by a live or leaked descriptor")
    assert marker.read_text(encoding="utf-8") == "acquired"

print("Agent 11 C-08 partial multi-directory acquisition cleanup test passed.")


# Agent 11 / C-12: an exception after the complete lifecycle lock set has been
# acquired must release all lease descriptors. A fresh interpreter using the
# same Sidecar/state identity must enter the lifecycle body successfully.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_parent = root / "state"
    sidecar_parent = root / "sidecar"
    state_parent.mkdir(mode=0o700)
    sidecar_parent.mkdir(mode=0o700)
    state_parent.chmod(0o700)
    sidecar_parent.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_path = sidecar_parent / "sidecar.json"
    marker = root / "after-exception"

    @lifecycle._serialized_lifecycle
    def fail_inside_lease(*, state_file, sidecar_file):
        raise RuntimeError("injected exception after full lease acquisition")

    try:
        fail_inside_lease(state_file=state_path, sidecar_file=sidecar_path)
    except RuntimeError as exc:
        assert "injected exception" in str(exc)
    else:
        raise AssertionError("injected lifecycle exception was not propagated")

    child_code = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker = map(Path, sys.argv[2:5])
@life._serialized_lifecycle
def operation(state_file, sidecar_file):
    marker.write_text("entered", encoding="utf-8")
operation(state, sidecar)
"""
    child = subprocess.Popen(
        [
            sys.executable, "-c", child_code, str(ROOT / "lib"),
            str(state_path), str(sidecar_path), str(marker),
        ],
        close_fds=True,
    )
    try:
        assert child.wait(timeout=15) == 0, "fresh interpreter could not enter after lifecycle exception"
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        raise AssertionError("exception after full acquisition leaked a lifecycle lease")
    assert marker.read_text(encoding="utf-8") == "entered"

print("Agent 11 C-12 exception-after-full-acquisition cleanup test passed.")


# Agent 11 / C-13: replace a participating directory pathname after the last
# kernel lock acquisition but before ordered_directory_lease yields. The
# lifecycle wrapper must fail closed before the decorated body can mutate
# Panel state, and all pinned descriptors must be cleaned up.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_parent = root / "state"
    sidecar_parent = root / "sidecar"
    state_parent.mkdir(mode=0o700)
    sidecar_parent.mkdir(mode=0o700)
    state_parent.chmod(0o700)
    sidecar_parent.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_path = sidecar_parent / "sidecar.json"
    retired_parent = root / "state-retired"
    marker = root / "must-not-enter"
    original_state_identity = (state_parent.stat().st_dev, state_parent.stat().st_ino)

    real_flock = whitelist_candidate.fcntl.flock
    exclusive_acquisitions = {"count": 0}
    replaced = {"done": False}

    def replace_state_parent_after_last_lock(descriptor, operation):
        result = real_flock(descriptor, operation)
        if operation & whitelist_candidate.fcntl.LOCK_EX:
            exclusive_acquisitions["count"] += 1
            if exclusive_acquisitions["count"] == 4 and not replaced["done"]:
                state_parent.rename(retired_parent)
                state_parent.mkdir(mode=0o700)
                state_parent.chmod(0o700)
                replaced["done"] = True
        return result

    @lifecycle._serialized_lifecycle
    def operation(*, state_file, sidecar_file):
        marker.write_text("entered", encoding="utf-8")

    whitelist_candidate.fcntl.flock = replace_state_parent_after_last_lock
    try:
        try:
            operation(state_file=state_path, sidecar_file=sidecar_path)
        except lifecycle.ClientWhitelistLifecycleError as exc:
            assert "identity changed" in str(exc) or "pathname changed" in str(exc), str(exc)
        else:
            raise AssertionError("lifecycle entered after state directory pathname replacement")
    finally:
        whitelist_candidate.fcntl.flock = real_flock

    assert exclusive_acquisitions["count"] == 4, exclusive_acquisitions
    assert replaced["done"] is True
    assert not marker.exists(), "Panel-mutation point ran after pathname identity replacement"
    new_state_identity = (state_parent.stat().st_dev, state_parent.stat().st_ino)
    assert new_state_identity != original_state_identity
    assert retired_parent.is_dir()

print("Agent 11 C-13 pathname replacement before lifecycle entry test passed.")


# Agent 11 / C-14: exercise deterministic directory ordering across distinct
# filesystem devices when the runner exposes one (normally /dev/shm vs the
# runner temporary filesystem). Skip only when the environment has no second
# writable device; do not infer multi-device coverage in that case.
with tempfile.TemporaryDirectory() as temp:
    disk_parent = Path(temp) / "disk"
    disk_parent.mkdir(mode=0o700)
    disk_parent.chmod(0o700)
    shm_root = Path("/dev/shm")
    if not shm_root.is_dir() or os.stat(shm_root).st_dev == os.stat(disk_parent).st_dev:
        print("Agent 11 C-14 multi-device lock ordering NOT APPLICABLE: no distinct writable /dev/shm device")
    else:
        shm_parent = Path(tempfile.mkdtemp(prefix="server-deployment-f02-", dir=str(shm_root)))
        shm_parent.chmod(0o700)
        assert os.stat(shm_parent).st_dev != os.stat(disk_parent).st_dev

        ready_read, ready_write = os.pipe()
        status_read, status_write = os.pipe()
        command_read, command_write = os.pipe()
        allow_read, allow_write = os.pipe()
        child_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
disk, shm = Path(sys.argv[2]), Path(sys.argv[3])
ready_fd, status_fd, command_fd, allow_fd = map(int, sys.argv[4:8])
os.write(ready_fd, b"R")
if os.read(command_fd, 1) != b"G":
    raise SystemExit(71)
os.write(status_fd, b"T")
with ordered_directory_lease((shm, disk)):
    os.write(status_fd, b"E")
    if os.read(allow_fd, 1) != b"X":
        raise SystemExit(72)
"""
        child = subprocess.Popen(
            [
                sys.executable, "-c", child_code, str(ROOT / "lib"),
                str(disk_parent), str(shm_parent),
                str(ready_write), str(status_write), str(command_read), str(allow_read),
            ],
            pass_fds=(ready_write, status_write, command_read, allow_read),
            close_fds=True,
        )
        os.close(ready_write)
        os.close(status_write)
        os.close(command_read)
        os.close(allow_read)
        assert os.read(ready_read, 1) == b"R"
        with whitelist_candidate.ordered_directory_lease((disk_parent, shm_parent)):
            os.write(command_write, b"G")
            assert os.read(status_read, 1) == b"T", "reverse-order process did not attempt multi-device acquisition"
        assert os.read(status_read, 1) == b"E", "reverse-order process did not enter after lease release"
        os.write(allow_write, b"X")
        assert child.wait(timeout=15) == 0
        os.close(ready_read)
        os.close(status_read)
        os.close(command_write)
        os.close(allow_write)
        shm_parent.rmdir()
        print("Agent 11 C-14 distinct-device deterministic lock-order test passed.")


def _agent11_make_lifecycle_fixture(root: Path, *, active: bool, with_sidecar: bool):
    if active:
        fixture = build_active_subprocess_fixture(root, with_sidecar=with_sidecar)
        api_path = fixture["api_path"]
        state_path = fixture["state_path"]
        panel_path = fixture["panel_path"]
        sidecar_path = fixture["sidecar_path"]
        backup_dir = fixture["backup_dir"]
        original_panel = fixture["original_panel"]
        managed_panel = fixture["managed_panel"]
        baseline_raw = fixture["baseline_raw"]
        managed_raw = fixture["managed_raw"]
    else:
        api_path = api_state(root)
        panel = FakePanel()
        original_panel = copy.deepcopy(panel.templates)
        managed_panel = None
        state_path = root / "routing" / "lifecycle.json"
        panel_path = root / "routing" / "fake-panel.json"
        sidecar_path = root / "routing" / "sidecar.json"
        backup_dir = root / "routing" / "backups"
        panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        panel_path.parent.chmod(0o700)
        panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
        panel_path.chmod(0o600)
        baseline_raw = None
        managed_raw = None
        fixture = None
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    return {
        "fixture": fixture,
        "api_path": api_path,
        "state_path": state_path,
        "panel_path": panel_path,
        "sidecar_path": sidecar_path,
        "backup_dir": backup_dir,
        "artifact_path": artifact_path,
        "overrides_path": overrides_path,
        "provider_path": provider_path,
        "original_panel": original_panel,
        "managed_panel": managed_panel,
        "baseline_raw": baseline_raw,
        "managed_raw": managed_raw,
    }


def _agent11_child_args(bundle, mode, ready_fd=-1, release_fd=-1, result_name="child-result.json", crash_at=0):
    result_path = bundle["state_path"].parent / result_name
    args = [
        sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
        str(bundle["api_path"]), str(bundle["state_path"]), str(bundle["panel_path"]),
        str(bundle["sidecar_path"]), str(bundle["backup_dir"]),
        str(bundle["artifact_path"]), str(bundle["overrides_path"]),
        str(bundle["provider_path"]), str(result_path), mode, str(crash_at),
        str(ready_fd), str(release_fd),
    ]
    return args, result_path


def _agent11_assert_resource_lease_held(sidecar_path: Path):
    canonical = Path(os.path.abspath(os.path.normpath(os.fspath(sidecar_path))))
    lock_directory, _resource_id, _anchor = (
        lifecycle._sidecar_resource_lock_directory(canonical)
    )
    descriptor = os.open(
        lock_directory,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        else:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            raise AssertionError("lifecycle operation did not retain the stable Sidecar resource lease")
    finally:
        os.close(descriptor)


def _agent11_run_recovery_contender(bundle):
    ready_read, ready_write = os.pipe()
    args, result_path = _agent11_child_args(
        bundle, "recover-race", ready_write, -1, "recovery-contender-result.json"
    )
    process = subprocess.Popen(args, pass_fds=(ready_write,), close_fds=True)
    os.close(ready_write)
    assert os.read(ready_read, 1) == b"T", "recovery child did not reach its lifecycle entrypoint"
    os.close(ready_read)
    return process, result_path


def _agent11_run_operation_recovery_pair(name, operation_mode, *, active, with_sidecar, expected_terminal, expected_last_result, operation_failure=False):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        bundle = _agent11_make_lifecycle_fixture(root, active=active, with_sidecar=with_sidecar)
        ready_read, ready_write = os.pipe()
        release_read, release_write = os.pipe()
        operation_args, _ = _agent11_child_args(
            bundle, operation_mode, ready_write, release_read, name + "-operation-result.json"
        )
        operation = subprocess.Popen(
            operation_args, pass_fds=(ready_write, release_read), close_fds=True
        )
        os.close(ready_write)
        os.close(release_read)
        marker = os.read(ready_read, 1)
        assert marker in {b"A", b"C"}, f"{name}: lifecycle operation did not reach its barrier: {marker!r}"

        recovery, recovery_result = _agent11_run_recovery_contender(bundle)
        assert operation.poll() is None, f"{name}: operation left its barrier before recovery attempted"
        _agent11_assert_resource_lease_held(bundle["sidecar_path"])

        os.write(release_write, b"R")
        os.close(release_write)
        try:
            operation_status = operation.wait(timeout=45)
            recovery_status = recovery.wait(timeout=45)
        except subprocess.TimeoutExpired:
            operation.kill()
            recovery.kill()
            operation.wait(timeout=5)
            recovery.wait(timeout=5)
            raise AssertionError(f"{name}: operation/recovery subprocess did not terminate")
        os.close(ready_read)

        if operation_failure:
            assert operation_status != 0, f"{name}: injected operation failure did not occur"
        else:
            assert operation_status == 0, f"{name}: lifecycle operation failed with status {operation_status}"
        assert recovery_status == 0, f"{name}: recovery contender failed with status {recovery_status}"
        contender = json.loads(recovery_result.read_text(encoding="utf-8"))
        assert contender.get("status") == "NOT_REQUIRED", (name, contender)

        terminal = lifecycle._load_state(bundle["state_path"])
        assert terminal["status"] == expected_terminal, (name, terminal)
        assert terminal.get("last_transaction", {}).get("result") == expected_last_result, (name, terminal)
        archives = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in Path(str(bundle["state_path"]) + ".transactions").glob("*.json")
        ]
        assert len(archives) == 1, (name, archives)
        expected_phase = "ROLLED_BACK" if operation_failure else "COMMITTED"
        assert archives[0]["phase"] == expected_phase, (name, archives[0])
        assert terminal["last_transaction"]["transaction_id"] == archives[0]["transaction_id"], (
            name, terminal["last_transaction"], archives[0]["transaction_id"]
        )
        if operation_failure:
            assert terminal["last_recovery"]["transaction_id"] == archives[0]["transaction_id"], (
                name, terminal["last_recovery"], archives[0]["transaction_id"]
            )
        backup = Path(archives[0]["backup"])
        assert backup.is_file(), f"{name}: durable recovery backup was not retained"
        backup_raw = backup.read_bytes()

        panel_after = json.loads(bundle["panel_path"].read_text(encoding="utf-8"))
        if expected_terminal == "OFF":
            assert panel_after == bundle["original_panel"], f"{name}: OFF Panel before-image mismatch"
        elif operation_failure:
            assert panel_after == bundle["managed_panel"], f"{name}: compensation did not restore managed Panel images"
        else:
            for record in terminal.get("templates", []):
                assert panel_after[record["uuid"]][record["field"]] == record["managed_payload"][record["field"]], (
                    name, record["format"]
                )

        if bundle["managed_raw"] is not None and expected_terminal == "ACTIVE":
            assert bundle["sidecar_path"].read_bytes() == bundle["managed_raw"], f"{name}: managed Sidecar raw bytes changed"
        elif bundle["baseline_raw"] is not None and expected_terminal == "OFF":
            assert bundle["sidecar_path"].read_bytes() == bundle["baseline_raw"], f"{name}: baseline Sidecar raw bytes changed"
        elif expected_terminal == "OFF" and bundle["fixture"] is None:
            assert not bundle["sidecar_path"].exists(), f"{name}: unexpected Sidecar publication"
        assert backup.is_file() and backup.read_bytes() == backup_raw
        print(f"Agent 11 {name} Recovery-vs-{operation_mode} end-to-end subprocess test passed.")




# Claude N-1: DISABLE times out after each selected Panel PATCH has been
# durably committed by the fake Panel. Compensation must restore the complete
# managed Panel/Sidecar before-image, preserve the transaction ID and terminal
# ACTIVE state, and make repeated Recovery NOT_REQUIRED.
for failed_patch in range(1, 6):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        bundle = _agent11_make_lifecycle_fixture(root, active=True, with_sidecar=True)
        child_args, _ = _agent11_child_args(
            bundle,
            "disable-timeout-after-commit",
            result_name=f"n1-patch-{failed_patch}-result.json",
            crash_at=failed_patch,
        )
        child = subprocess.Popen(child_args, close_fds=True)
        assert child.wait(timeout=45) != 0, (
            f"N-1 committed Panel PATCH timeout was not surfaced at ordinal {failed_patch}"
        )
        terminal = lifecycle._load_state(bundle["state_path"])
        assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal, terminal
        archive_files = list(Path(str(bundle["state_path"]) + ".transactions").glob("*.json"))
        assert len(archive_files) == 1
        archive = json.loads(archive_files[0].read_text(encoding="utf-8"))
        assert archive["phase"] == "ROLLED_BACK"
        transaction_id = archive["transaction_id"]
        assert terminal["last_transaction"]["transaction_id"] == transaction_id
        assert terminal["last_recovery"]["transaction_id"] == transaction_id
        assert json.loads(bundle["panel_path"].read_text(encoding="utf-8")) == bundle["managed_panel"]
        assert bundle["sidecar_path"].read_bytes() == bundle["managed_raw"]
        recovery_args, recovery_result = _agent11_child_args(
            bundle, "recover", result_name=f"n1-patch-{failed_patch}-repeat.json"
        )
        repeat = subprocess.Popen(recovery_args, close_fds=True)
        assert repeat.wait(timeout=45) == 0
        assert json.loads(recovery_result.read_text(encoding="utf-8"))["status"] == "NOT_REQUIRED"
print("Claude N-1 every Panel PATCH timeout-after-commit compensation and repeated Recovery passed.")


# N-1 Sidecar counterpart: the Sidecar restore exchange itself commits and then
# returns a timeout. DISABLE compensation must put Panel and Sidecar back to
# the ACTIVE managed image and archive the same transaction as ROLLED_BACK.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    bundle = _agent11_make_lifecycle_fixture(root, active=True, with_sidecar=True)
    child_args, _ = _agent11_child_args(
        bundle, "disable-sidecar-restore-timeout", result_name="n1-sidecar-result.json"
    )
    child = subprocess.Popen(child_args, close_fds=True)
    assert child.wait(timeout=45) != 0, "N-1 Sidecar exchange timeout was not surfaced"
    terminal = lifecycle._load_state(bundle["state_path"])
    assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal
    archives = list(Path(str(bundle["state_path"]) + ".transactions").glob("*.json"))
    assert len(archives) == 1
    archive = json.loads(archives[0].read_text(encoding="utf-8"))
    assert archive["phase"] == "ROLLED_BACK"
    assert terminal["last_transaction"]["transaction_id"] == archive["transaction_id"]
    assert terminal["last_recovery"]["transaction_id"] == archive["transaction_id"]
    assert json.loads(bundle["panel_path"].read_text(encoding="utf-8")) == bundle["managed_panel"]
    assert bundle["sidecar_path"].read_bytes() == bundle["managed_raw"]
    recovery_args, recovery_result = _agent11_child_args(
        bundle, "recover", result_name="n1-sidecar-repeat.json"
    )
    repeat = subprocess.Popen(recovery_args, close_fds=True)
    assert repeat.wait(timeout=45) == 0
    assert json.loads(recovery_result.read_text(encoding="utf-8"))["status"] == "NOT_REQUIRED"
print("Claude N-1 Sidecar exchange timeout-after-commit compensation and repeated Recovery passed.")

# Claude N-2: a second terminal archive call may carry only an append-only
# recovery_evidence extension. The original archive remains immutable and
# raw-byte identical; changing a BEFORE/AFTER image must still fail closed.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_path = root / "routing" / "lifecycle.json"
    state_path.parent.mkdir(mode=0o700)
    state_path.parent.chmod(0o700)
    empty = {}
    journal = {
        "schema_version": 2,
        "transaction_id": uuid.uuid4().hex,
        "operation": "APPLY",
        "phase": "COMPENSATING",
        "started_at": lifecycle._now(),
        "previous_lifecycle_state": None,
        "resources": [],
        "sidecar_before": lifecycle._journal_sidecar(empty, False),
        "sidecar_after": lifecycle._journal_sidecar(empty, False),
        "backup": None,
        "backup_sha256": None,
        "recovery_evidence": [{"at": "t1", "phase": "COMPENSATION_VERIFIED"}],
    }
    first = lifecycle._archive_transaction_journal(state_path, journal, "ROLLED_BACK")
    archive_path = Path(first["journal_file"])
    archived_bytes = archive_path.read_bytes()
    retry = copy.deepcopy(journal)
    retry["recovery_evidence"].append({"at": "t2", "phase": "TERMINAL_STATE_RETRY"})
    second = lifecycle._archive_transaction_journal(state_path, retry, "ROLLED_BACK")
    assert second["journal_sha256"] == first["journal_sha256"]
    assert archive_path.read_bytes() == archived_bytes
    changed = copy.deepcopy(retry)
    changed["sidecar_after"]["payload"] = {"operator": "foreign"}
    changed["sidecar_after"]["sha256"] = whitelist_api._sha256(changed["sidecar_after"]["payload"])
    try:
        lifecycle._archive_transaction_journal(state_path, changed, "ROLLED_BACK")
    except lifecycle.ClientWhitelistLifecycleError:
        pass
    else:
        raise AssertionError("N-2 accepted a changed immutable terminal Sidecar image")
print("Claude N-2 terminal archive retry evidence-prefix/idempotence passed.")


# Claude N-2 / R2 end-to-end: Recovery is interrupted after the ROLLED_BACK
# terminal archive is durable but before OFF state publication. A second
# Recovery must accept monotonic evidence growth and complete the same tx.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    panel = FakePanel()
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar_path
    )
    api_path = api_state(root)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert preview["status"] == "READY", preview

    real_write_state = lifecycle._write_state
    class RecoveryTerminalCrash(BaseException):
        pass
    def crash_before_off_terminal(path, state):
        if state.get("status") == "OFF" and "transaction_journal" not in state:
            raise RecoveryTerminalCrash("injected crash after ROLLED_BACK archive")
        return real_write_state(path, state)
    lifecycle._write_state = crash_before_off_terminal
    try:
        try:
            lifecycle.recover_interrupted_lifecycle(
                confirmed=True,
                expected_state_sha256=preview["state_sha256"],
                expected_transaction_id=journal["transaction_id"],
                client_whitelist_state_file=api_path,
                sidecar_file=sidecar_path,
                state_file=state_path,
                template_api_call_fn=panel,
            )
        except RecoveryTerminalCrash:
            pass
        else:
            raise AssertionError("N-2 recovery did not stop between archive and terminal state")
    finally:
        lifecycle._write_state = real_write_state

    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "APPLYING" and "transaction_journal" in interrupted
    archive_files = list(Path(str(state_path) + ".transactions").glob("*.json"))
    assert len(archive_files) == 1
    archive_path = archive_files[0]
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    assert archive["phase"] == "ROLLED_BACK"
    assert archive["transaction_id"] == journal["transaction_id"]
    archived_raw = archive_path.read_bytes()

    repeated_preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert repeated_preview["status"] == "READY", repeated_preview
    repeated = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=repeated_preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert repeated["status"] == "OFF", repeated
    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "OFF" and "transaction_journal" not in terminal
    assert terminal["last_transaction"]["transaction_id"] == journal["transaction_id"]
    assert archive_path.read_bytes() == archived_raw, "idempotent recovery rewrote terminal archive"
    final_preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=panel,
    )
    assert final_preview["status"] == "NOT_REQUIRED"
print("Claude N-2 Recovery after durable ROLLED_BACK archive and before terminal state passed.")



# Claude N-3: one-off failures before the final ACTIVE checkpoint write, while
# writing its JSON payload, during file fsync, during atomic replacement, and
# during parent-directory fsync after replacement must all leave a recoverable
# COMMIT_INTENT journal. A fresh interpreter completes ACTIVE and repeat
# Recovery becomes NOT_REQUIRED.
for failure_mode in (
    "apply-final-active-io-failure",
    "apply-final-active-data-write-failure",
    "apply-final-active-file-fsync-failure",
    "apply-final-active-replace-failure",
    "apply-final-active-directory-fsync-failure",
):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        bundle = _agent11_make_lifecycle_fixture(root, active=False, with_sidecar=False)
        apply_args, _apply_result = _agent11_child_args(
            bundle, failure_mode, result_name="n3-apply-result.json"
        )
        apply_process = subprocess.Popen(apply_args, close_fds=True)
        assert apply_process.wait(timeout=45) != 0, (
            f"N-3 injected terminal state failure was not surfaced: {failure_mode}"
        )
        interrupted = lifecycle._load_state(bundle["state_path"])
        assert interrupted["status"] == "RECOVERY_REQUIRED", (failure_mode, interrupted)
        assert "transaction_journal" in interrupted, (
            failure_mode, "COMMIT_INTENT journal lost after final ACTIVE checkpoint failed"
        )
        assert interrupted["transaction_journal"]["phase"] == "COMMIT_INTENT"
        archives = list(Path(str(bundle["state_path"]) + ".transactions").glob("*.json"))
        assert len(archives) == 1 and json.loads(archives[0].read_text())["phase"] == "COMMITTED"
        recovery_args, recovery_result = _agent11_child_args(
            bundle, "recover", result_name="n3-recovery-result.json"
        )
        recovery_process = subprocess.Popen(recovery_args, close_fds=True)
        assert recovery_process.wait(timeout=45) == 0, failure_mode
        assert json.loads(recovery_result.read_text(encoding="utf-8"))["status"] == "ACTIVE"
        terminal = lifecycle._load_state(bundle["state_path"])
        assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal
        repeated_args, repeated_result = _agent11_child_args(
            bundle, "recover", result_name="n3-repeated-recovery-result.json"
        )
        repeated = subprocess.Popen(repeated_args, close_fds=True)
        assert repeated.wait(timeout=45) == 0, failure_mode
        assert json.loads(repeated_result.read_text(encoding="utf-8"))["status"] == "NOT_REQUIRED"
print("Claude N-3 write/file-fsync/replace/directory-fsync failures retain journal and recover successfully.")

# Claude N-4: one lifecycle state path cannot be bound to two Sidecar paths.
# This is the reverse direction of the existing C-09 Sidecar -> state test.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_parent = root / "state"
    sidecar_a_parent = root / "sidecar-a"
    sidecar_b_parent = root / "sidecar-b"
    for directory in (state_parent, sidecar_a_parent, sidecar_b_parent):
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_a = sidecar_a_parent / "sidecar.json"
    sidecar_b = sidecar_b_parent / "sidecar.json"
    marker = root / "panel-mutation-marker"

    @lifecycle._serialized_lifecycle
    def operation(state_file, sidecar_file, marker_value):
        with marker_value.open("a", encoding="utf-8") as stream:
            stream.write(str(sidecar_file) + "\n")

    operation(state_path, sidecar_a, marker)
    try:
        operation(state_path, sidecar_b, marker)
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "already bound" in str(exc) or "different canonical Sidecar" in str(exc), str(exc)
    else:
        raise AssertionError("N-4 allowed one lifecycle state_file to bind to two Sidecar paths")
    assert marker.read_text(encoding="utf-8") == str(sidecar_a) + "\n"
print("Claude N-4 reverse state_file-to-Sidecar identity binding passed.")


# Claude N-5: new interrupted journals record the exact normalized Sidecar
# path. A different or absent Sidecar path is refused before Panel GET/PATCH.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    alternate_sidecar = root / "routing" / "typo-sidecar.json"
    panel = FakePanel()
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar_path
    )
    assert journal["schema_version"] == 3
    assert journal["sidecar_path"] == str(sidecar_path.absolute())
    api_path = api_state(root)
    calls = {"count": 0}
    def unexpected_panel(*args, **kwargs):
        calls["count"] += 1
        raise AssertionError("alternate Sidecar Recovery reached Panel API")
    for recover_preview in (True, False):
        try:
            if recover_preview:
                lifecycle.preview_recovery(
                    client_whitelist_state_file=api_path, sidecar_file=alternate_sidecar,
                    state_file=state_path, template_api_call_fn=unexpected_panel,
                )
            else:
                lifecycle.recover_interrupted_lifecycle(
                    confirmed=True,
                    expected_state_sha256=lifecycle._load_state(state_path)["state_sha256"],
                    expected_transaction_id=journal["transaction_id"],
                    client_whitelist_state_file=api_path,
                    sidecar_file=alternate_sidecar,
                    state_file=state_path,
                    template_api_call_fn=unexpected_panel,
                )
        except lifecycle.ClientWhitelistLifecycleError as exc:
            assert "Sidecar path" in str(exc) or "canonical Sidecar" in str(exc), str(exc)
        else:
            raise AssertionError("N-5 Recovery accepted an alternate Sidecar path")
    assert calls["count"] == 0, calls
    assert lifecycle._load_state(state_path)["status"] == "APPLYING"
print("Claude N-5 Recovery bound to the exact journal Sidecar path passed.")


# Claude N-6: read-only preview with an existing 0755 state parent must fail
# closed without mutating that parent's mode.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    shared = root / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    state_path = shared / "lifecycle.json"
    api_path = api_state(root)
    sidecar_path = root / "sidecar" / "sidecar.json"
    try:
        lifecycle.preview_recovery(
            client_whitelist_state_file=api_path,
            sidecar_file=sidecar_path,
            state_file=state_path,
            template_api_call_fn=FakePanel(),
        )
    except lifecycle.ClientWhitelistLifecycleError:
        pass
    else:
        raise AssertionError("N-6 accepted a non-private existing state parent")
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755, (
        "read-only preview changed an existing directory permission"
    )
    try:
        whitelist_api._atomic_private_json(shared / "state.json", {"sentinel": True})
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("private JSON writer silently chmod'd an existing shared directory")
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755, (
        "private JSON writer changed an existing directory permission"
    )
print("Claude N-6 read-only preview and private JSON writer preserve pre-existing directory permissions passed.")


# N-6 backup path: backup preparation must not chmod an existing shared
# directory. It must reject the existing mode and leave it byte-for-byte intact.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    shared_backup = root / "shared-backups"
    shared_backup.mkdir(mode=0o755)
    shared_backup.chmod(0o755)
    try:
        whitelist_api._write_unique_backup(shared_backup, {"sentinel": True})
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("backup preparation silently chmod'd an existing shared directory")
    assert stat.S_IMODE(shared_backup.stat().st_mode) == 0o755
print("Claude N-6 backup directory preparation preserves existing permissions.")



# Claude N-7 / R8: bounded trust-model statement. Directory pathname identity
# is validated after acquisition and before lifecycle entry; a hostile same-UID
# actor renaming/replacing it after yield bypasses advisory flock. Such actors
# remain trusted, rather than being misrepresented as serialized by this lease.
print("Claude N-7 post-entry same-UID pathname replacement remains an explicit trust-boundary limitation.")


# N-4 concurrent registration: two processes attempt to bind the same state
# path to different Sidecar paths simultaneously. Exactly one registry wins;
# the loser is rejected before entering the decorated lifecycle body.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_parent = root / "state"
    sidecar_a_parent = root / "sidecar-a"
    sidecar_b_parent = root / "sidecar-b"
    for directory in (state_parent, sidecar_a_parent, sidecar_b_parent):
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_a = sidecar_a_parent / "sidecar.json"
    sidecar_b = sidecar_b_parent / "sidecar.json"
    entered_log = root / "concurrent-registration-entered.log"
    outcomes = [root / "registration-a.json", root / "registration-b.json"]
    start_pipes = [os.pipe(), os.pipe()]
    attempt_pipes = [os.pipe(), os.pipe()]
    child_code = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker, result = map(Path, sys.argv[2:6])
start_fd, attempt_fd = map(int, sys.argv[6:8])
os.write(attempt_fd, b"T")
if os.read(start_fd, 1) != b"G":
    raise SystemExit(91)
@life._serialized_lifecycle
def operation(state_file, sidecar_file):
    with marker.open("a", encoding="utf-8") as stream:
        stream.write(str(sidecar_file) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
try:
    operation(state, sidecar)
except life.ClientWhitelistLifecycleError as exc:
    result.write_text(json.dumps({"result":"REJECTED","error":str(exc)}), encoding="utf-8")
else:
    result.write_text(json.dumps({"result":"ACCEPTED"}), encoding="utf-8")
"""
    processes = []
    for index, sidecar in enumerate((sidecar_a, sidecar_b)):
        start_read, start_write = start_pipes[index]
        attempt_read, attempt_write = attempt_pipes[index]
        process = subprocess.Popen(
            [
                sys.executable, "-c", child_code, str(ROOT / "lib"),
                str(state_path), str(sidecar), str(entered_log), str(outcomes[index]),
                str(start_read), str(attempt_write),
            ],
            pass_fds=(start_read, attempt_write),
            close_fds=True,
        )
        os.close(start_read)
        os.close(attempt_write)
        processes.append(process)
    for index in range(2):
        assert os.read(attempt_pipes[index][0], 1) == b"T"
    for index in range(2):
        os.write(start_pipes[index][1], b"G")
        os.close(start_pipes[index][1])
    statuses = [process.wait(timeout=30) for process in processes]
    for read_fd, _write_fd in attempt_pipes:
        os.close(read_fd)
    assert statuses == [0, 0], statuses
    results = [json.loads(path.read_text(encoding="utf-8")) for path in outcomes]
    assert sorted(item["result"] for item in results) == ["ACCEPTED", "REJECTED"], results
    entered = entered_log.read_text(encoding="utf-8").splitlines()
    assert len(entered) == 1 and entered[0] in {str(sidecar_a), str(sidecar_b)}, entered
print("Claude N-4 concurrent state_file-to-Sidecar registration has exactly one winner.")


# N-4 corruption: corrupt the reverse registry after one valid binding. A
# subsequent call must fail closed instead of silently recreating or repairing it.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_parent = root / "state"
    sidecar_parent = root / "sidecar"
    state_parent.mkdir(mode=0o700)
    sidecar_parent.mkdir(mode=0o700)
    state_parent.chmod(0o700)
    sidecar_parent.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_path = sidecar_parent / "sidecar.json"
    marker = root / "registry-corruption-marker"

    @lifecycle._serialized_lifecycle
    def operation(state_file, sidecar_file):
        marker.write_text("entered", encoding="utf-8")

    operation(state_path, sidecar_path)
    state_lock_directory, _state_hash = lifecycle._state_resource_lock_directory(state_path)
    state_registry = state_lock_directory / "state-identity.json"
    state_registry.write_bytes(b'{"schema_version":1,"schema_version":2}')
    state_registry.chmod(0o600)
    marker.unlink()
    try:
        operation(state_path, sidecar_path)
    except lifecycle.ClientWhitelistLifecycleError:
        pass
    else:
        raise AssertionError("N-4 silently repaired a corrupt reverse resource registry")
    assert not marker.exists()
print("Claude N-4 corrupt state-to-Sidecar registry fails closed.")


# N-4 legacy migration: a schema-v2 interrupted journal may be resumed only
# when the pre-existing Agent 11 Sidecar -> state registry proves its exact
# path. Without that historical binding, Recovery fails closed.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    state_parent = root / "routing"
    state_parent.mkdir(mode=0o700)
    state_parent.chmod(0o700)
    state_path = state_parent / "lifecycle.json"
    sidecar_path = state_parent / "sidecar.json"
    marker = root / "legacy-migration-marker"

    @lifecycle._serialized_lifecycle
    def register_pair(state_file, sidecar_file):
        marker.write_text("registered", encoding="utf-8")

    register_pair(state_path, sidecar_path)
    panel = FakePanel()
    globals()["root"] = root
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar_path
    )
    interrupted = lifecycle._load_state(state_path)
    interrupted["transaction_journal"]["schema_version"] = 2
    interrupted["transaction_journal"].pop("sidecar_path", None)
    lifecycle._write_state(state_path, interrupted)

    state_lock_directory, _state_hash = lifecycle._state_resource_lock_directory(state_path)
    state_registry = state_lock_directory / "state-identity.json"
    state_registry.unlink()
    marker.unlink()

    # The historical Sidecar -> state registry is sufficient to migrate an
    # already interrupted legacy journal to the new reverse registry.
    register_pair(state_path, sidecar_path)
    assert marker.read_text(encoding="utf-8") == "registered"
    assert state_registry.is_file()

    # Removing both canonical registries simulates a pre-Agent-11 legacy
    # interrupted journal with no defensible Sidecar identity.
    state_registry.unlink()
    sidecar_lock_directory, _resource_sha, _anchor = (
        lifecycle._sidecar_resource_lock_directory(sidecar_path)
    )
    sidecar_registry = sidecar_lock_directory / "resource-identity.json"
    sidecar_registry.unlink()
    marker.unlink()
    try:
        register_pair(state_path, sidecar_path)
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "no prior canonical Sidecar binding" in str(exc), str(exc)
    else:
        raise AssertionError("N-4 accepted a legacy interrupted state with no canonical Sidecar registry")
    assert not marker.exists()
print("Claude N-4 legacy one-way registry migration and unbound legacy fail-closed passed.")



# Claude N-7 / historical R8: replacing the state/Sidecar parent after a
# supported lifecycle writer enters must not let another supported writer for
# the same canonical Sidecar enter concurrently. The persistent resource lock
# identity remains outside that replaceable parent pathname.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    shared_parent = root / "routing"
    shared_parent.mkdir(mode=0o700)
    shared_parent.chmod(0o700)
    state_path = shared_parent / "lifecycle.json"
    sidecar_path = shared_parent / "sidecar.json"
    moved_parent = root / "routing-moved"
    marker = root / "r8-entered.log"
    a_ready_read, a_ready_write = os.pipe()
    a_release_read, a_release_write = os.pipe()
    b_attempt_read, b_attempt_write = os.pipe()
    b_enter_read, b_enter_write = os.pipe()
    process_a_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker = map(Path, sys.argv[2:5])
ready_fd, release_fd = map(int, sys.argv[5:7])
@life._serialized_lifecycle
def hold(state_file, sidecar_file):
    with marker.open("a", encoding="utf-8") as stream:
        stream.write("A\n"); stream.flush(); os.fsync(stream.fileno())
    os.write(ready_fd, b"A")
    if os.read(release_fd, 1) != b"R":
        raise SystemExit(92)
hold(state, sidecar)
"""
    process_b_code = r"""
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing import client_whitelist_lifecycle as life
state, sidecar, marker = map(Path, sys.argv[2:5])
attempt_fd, entered_fd = map(int, sys.argv[5:7])
os.write(attempt_fd, b"T")
@life._serialized_lifecycle
def enter(state_file, sidecar_file):
    with marker.open("a", encoding="utf-8") as stream:
        stream.write("B\n"); stream.flush(); os.fsync(stream.fileno())
    os.write(entered_fd, b"B")
enter(state, sidecar)
"""
    process_a = subprocess.Popen(
        [
            sys.executable, "-c", process_a_code, str(ROOT / "lib"),
            str(state_path), str(sidecar_path), str(marker),
            str(a_ready_write), str(a_release_read),
        ],
        pass_fds=(a_ready_write, a_release_read),
        close_fds=True,
    )
    os.close(a_ready_write)
    os.close(a_release_read)
    assert os.read(a_ready_read, 1) == b"A"
    shared_parent.rename(moved_parent)
    shared_parent.mkdir(mode=0o700)
    shared_parent.chmod(0o700)
    process_b = subprocess.Popen(
        [
            sys.executable, "-c", process_b_code, str(ROOT / "lib"),
            str(state_path), str(sidecar_path), str(marker),
            str(b_attempt_write), str(b_enter_write),
        ],
        pass_fds=(b_attempt_write, b_enter_write),
        close_fds=True,
    )
    os.close(b_attempt_write)
    os.close(b_enter_write)
    assert os.read(b_attempt_read, 1) == b"T"
    ready, _, _ = select.select([b_enter_read], [], [], 0.25)
    assert not ready, "R8 second supported writer bypassed the stable Sidecar resource lease"
    assert marker.read_text(encoding="utf-8").splitlines() == ["A"]
    os.write(a_release_write, b"R")
    assert process_a.wait(timeout=20) == 0
    assert os.read(b_enter_read, 1) == b"B"
    assert process_b.wait(timeout=20) == 0
    assert marker.read_text(encoding="utf-8").splitlines() == ["A", "B"]
    for fd in (a_ready_read, a_release_write, b_attempt_read, b_enter_read):
        os.close(fd)
print("Claude N-7 historical R8 parent replacement remains serialized by stable resource locks.")


# Agent 11 / C-10: DISABLE is SIGKILLed after the baseline Sidecar candidate
# has been written and fsynced to its private staging inode but before
# RENAME_EXCHANGE publication. The Sidecar must remain byte-exact managed
# BEFORE, the journal/backup must survive, and fresh-interpreter recovery must
# compensate the already-restored Panel templates back to ACTIVE.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fixture = build_active_subprocess_fixture(root, with_sidecar=True)
    result_path = root / "disable-sidecar-stage-result.json"
    stage_marker = fixture["state_path"].parent / "disable-sidecar-stage-ready"
    injected_child = persistent_transaction_child.replace(
        'if mode == "disable-sidecar-restore-kill":',
        (
            'if mode == "disable-sidecar-stage-kill":\n'
            '        real_renameat2_at = api._renameat2_at\n'
            '        def kill_before_sidecar_publish(directory_fd, source, destination, flags):\n'
            '            if flags == 2 and destination == sidecar_path.name:\n'
            '                stage_path = sidecar_path.parent / source\n'
            '                assert stage_path.is_file() and not stage_path.is_symlink()\n'
            '                stage_fd = os.open(state_path.parent / "disable-sidecar-stage-ready", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n'
            '                try:\n'
            '                    os.write(stage_fd, os.fsencode(stage_path))\n'
            '                    os.fsync(stage_fd)\n'
            '                finally:\n'
            '                    os.close(stage_fd)\n'
            '                os.kill(os.getpid(), signal.SIGKILL)\n'
            '            return real_renameat2_at(directory_fd, source, destination, flags)\n'
            '        api._renameat2_at = kill_before_sidecar_publish\n'
            '    elif mode == "disable-sidecar-restore-kill":'
        ),
    )
    child_args = [
        sys.executable, "-c", injected_child, str(ROOT / "lib"),
        str(fixture["api_path"]), str(fixture["state_path"]), str(fixture["panel_path"]),
        str(fixture["sidecar_path"]), str(fixture["backup_dir"]),
        str(root / "unused-artifact"), str(root / "unused-overrides"),
        str(root / "unused-provider"), str(result_path),
    ]
    killed = subprocess.Popen([*child_args, "disable-sidecar-stage-kill", "0"])
    assert killed.wait(timeout=15) == -signal.SIGKILL, (
        "DISABLE did not SIGKILL after staging fsync and before Sidecar publication"
    )

    interrupted = lifecycle._load_state(fixture["state_path"])
    journal = interrupted["transaction_journal"]
    assert interrupted["status"] == "DISABLING"
    assert journal["operation"] == "DISABLE"
    assert any(
        item["phase"] == "SIDECAR_RESTORE_INTENT"
        for item in journal["recovery_evidence"]
    ), journal["recovery_evidence"]
    assert fixture["sidecar_path"].read_bytes() == fixture["managed_raw"], (
        "Sidecar changed even though SIGKILL occurred before RENAME_EXCHANGE"
    )
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["original_panel"]

    assert stage_marker.is_file()
    stage_path = Path(stage_marker.read_text(encoding="utf-8"))
    assert stage_path.is_file() and not stage_path.is_symlink()
    assert stage_path.stat().st_mode & 0o777 == 0o600
    expected_stage = base64.b64decode(
        journal["sidecar_after"]["raw_bytes_b64"], validate=True
    )
    assert stage_path.read_bytes() == expected_stage
    assert stage_path.read_bytes() == fixture["baseline_raw"]

    backup_files = list(fixture["backup_dir"].glob("client-whitelist-*.json"))
    assert backup_files, "DISABLE recovery backup was not retained"
    backup_bytes = {item: item.read_bytes() for item in backup_files}

    resumed = subprocess.Popen([*child_args, "recover", "0"])
    assert resumed.wait(timeout=15) == 0, "fresh interpreter failed to recover DISABLE stage crash"
    recovered = json.loads(result_path.read_text(encoding="utf-8"))
    assert recovered["status"] == "ACTIVE", recovered
    assert json.loads(fixture["panel_path"].read_text(encoding="utf-8")) == fixture["managed_panel"]
    assert fixture["sidecar_path"].read_bytes() == fixture["managed_raw"]
    terminal = lifecycle._load_state(fixture["state_path"])
    assert terminal["status"] == "ACTIVE" and "transaction_journal" not in terminal
    archives = list(Path(str(fixture["state_path"]) + ".transactions").glob("*.json"))
    assert archives and any(json.loads(path.read_text(encoding="utf-8"))["phase"] == "ROLLED_BACK" for path in archives)
    for item, raw in backup_bytes.items():
        assert item.is_file() and item.read_bytes() == raw, "recovery modified or removed the DISABLE backup"
    assert stage_path.is_file() and stage_path.read_bytes() == expected_stage, (
        "fresh recovery discarded the unpublished DISABLE stage evidence"
    )

print("Agent 11 C-10 DISABLE pre-publication temp-stage SIGKILL recovery test passed.")


# Agent 11 / C-01..C-06: independent subprocess concurrency permutations.
# Each operation uses the public lifecycle entrypoint and a file-backed Panel.
# Recovery/Reconcile contenders use their own interpreter and the same Sidecar
# resource registry and directory flock; a nonblocking lock probe proves that
# the first operation still owns the stable resource lease at the barrier.
# C-01: Recovery vs complete APPLY.
_agent11_run_operation_recovery_pair(
    "C-01", "apply", active=False, with_sidecar=False,
    expected_terminal="ACTIVE", expected_last_result="COMMITTED",
)

# C-02: Recovery vs complete UPDATE from the previous ACTIVE managed image.
_agent11_run_operation_recovery_pair(
    "C-02", "update", active=True, with_sidecar=False,
    expected_terminal="ACTIVE", expected_last_result="COMMITTED",
)

# C-03: Recovery vs complete DISABLE, including exact Sidecar restoration.
_agent11_run_operation_recovery_pair(
    "C-03", "disable", active=True, with_sidecar=True,
    expected_terminal="OFF", expected_last_result="COMMITTED",
)

# C-04: Recovery vs APPLY rollback after one Panel PATCH has succeeded.
_agent11_run_operation_recovery_pair(
    "C-04", "apply-rollback-race", active=False, with_sidecar=False,
    expected_terminal="OFF", expected_last_result="ROLLED_BACK", operation_failure=True,
)

# C-05: Recovery vs DISABLE compensation after one restore PATCH and a forced
# second-PATCH failure; compensation must preserve the exact ACTIVE state.
_agent11_run_operation_recovery_pair(
    "C-05", "disable-compensation-race", active=True, with_sidecar=True,
    expected_terminal="ACTIVE", expected_last_result="ROLLED_BACK", operation_failure=True,
)


# C-06: Recovery vs a successful, full Reconcile transaction. The fixture
# changes only Xray Client Whitelist-owned rules; ordinary operator settings
# remain byte-equivalent after ownership stripping. Reconcile adopts the
# changed managed payload, writes a durable backup and state checkpoint, while
# a concurrent Recovery process waits on the same Sidecar resource lease.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    bundle = _agent11_make_lifecycle_fixture(root, active=True, with_sidecar=False)
    state_path = bundle["state_path"]
    panel_path = bundle["panel_path"]
    sidecar_path = bundle["sidecar_path"]
    state = lifecycle._load_state(state_path)
    panel_data = json.loads(panel_path.read_text(encoding="utf-8"))

    xray_record = next(item for item in state["templates"] if item["format"] == "xray")
    xray_uuid = xray_record["uuid"]
    xray_field = xray_record["field"]
    previous_payload = {
        xray_field: {
            "routing": {
                "rules": [
                    {
                        "ruleTag": "server-deployment:client-whitelist:v1:managed-old",
                        "outboundTag": "proxy",
                    },
                    {"ruleTag": "operator:keep-this-rule", "outboundTag": "direct"},
                ]
            },
            "remnawave": {"addVirtualHostAsOutbound": True},
        }
    }
    current_payload = copy.deepcopy(previous_payload)
    current_payload[xray_field]["routing"]["rules"].insert(
        1,
        {
            "ruleTag": "server-deployment:client-whitelist:v1:managed-new",
            "outboundTag": "direct",
        },
    )
    xray_record["managed_payload"] = previous_payload
    xray_record["managed_sha256"] = whitelist_api._sha256(previous_payload)
    state["formats"] = ["xray"]
    state["templates"] = [xray_record]
    state["managed_sidecar"] = {"schema_version": 1, "templates": {}}
    state["managed_sidecar_existed"] = False
    panel_data[xray_uuid][xray_field] = copy.deepcopy(current_payload[xray_field])
    panel_path.write_text(json.dumps(panel_data, ensure_ascii=False), encoding="utf-8")
    panel_path.chmod(0o600)
    lifecycle._write_state(state_path, state)

    def c06_file_backed_panel(_panel, method, path, body=None):
        data = json.loads(panel_path.read_text(encoding="utf-8"))
        if method == "GET" and path == whitelist_api.TEMPLATE_LIST_PATH:
            return {
                "total": len(data),
                "templates": [
                    {
                        "uuid": item["uuid"],
                        "name": item["name"],
                        "templateType": item["templateType"],
                        "viewPosition": index,
                    }
                    for index, item in enumerate(data.values())
                ],
            }
        if method == "GET" and path.startswith(whitelist_api.TEMPLATE_LIST_PATH + "/"):
            return copy.deepcopy(data[path.rsplit("/", 1)[1]])
        raise AssertionError((method, path))

    preview = lifecycle.preview_managed_state_reconcile(
        client_whitelist_state_file=bundle["api_path"],
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=c06_file_backed_panel,
    )
    assert preview["status"] == "READY" and preview["can_reconcile"], preview
    state_before = state_path.read_bytes()
    panel_before = panel_path.read_bytes()
    assert not sidecar_path.exists()

    ready_read, ready_write = os.pipe()
    release_read, release_write = os.pipe()
    reconcile_args, reconcile_result = _agent11_child_args(
        bundle, "reconcile-race", ready_write, release_read, "reconcile-result.json"
    )
    reconcile_args.extend((preview["state_sha256"], preview["reconcile_sha256"]))
    reconcile_process = subprocess.Popen(
        reconcile_args, pass_fds=(ready_write, release_read), close_fds=True
    )
    os.close(ready_write)
    os.close(release_read)
    assert os.read(ready_read, 1) == b"C", (
        "Reconcile did not reach its in-lease successful snapshot barrier"
    )

    recovery, recovery_result = _agent11_run_recovery_contender(bundle)
    assert reconcile_process.poll() is None
    _agent11_assert_resource_lease_held(sidecar_path)
    os.write(release_write, b"R")
    os.close(release_write)
    try:
        assert reconcile_process.wait(timeout=45) == 0, "Reconcile child did not commit its state checkpoint"
        assert recovery.wait(timeout=45) == 0, "Recovery contender did not complete"
    except subprocess.TimeoutExpired:
        reconcile_process.kill()
        recovery.kill()
        reconcile_process.wait(timeout=5)
        recovery.wait(timeout=5)
        raise AssertionError("C-06 Reconcile/Recovery processes did not terminate")
    os.close(ready_read)

    reconcile_outcome = json.loads(reconcile_result.read_text(encoding="utf-8"))
    recovery_outcome = json.loads(recovery_result.read_text(encoding="utf-8"))
    assert reconcile_outcome["mode"] == "CLIENT_WHITELIST_LIFECYCLE_RECONCILED", reconcile_outcome
    assert reconcile_outcome["status"] == "ACTIVE", reconcile_outcome
    assert recovery_outcome["status"] == "NOT_REQUIRED", recovery_outcome

    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "ACTIVE"
    assert terminal["last_reconciliation"]["reconcile_sha256"] == preview["reconcile_sha256"]
    assert terminal["last_reconciliation"]["previous_state_sha256"] == preview["state_sha256"]
    assert state_path.read_bytes() != state_before, "successful Reconcile did not publish a new lifecycle checkpoint"
    assert panel_path.read_bytes() == panel_before, "Reconcile unexpectedly mutated Panel state"
    assert not sidecar_path.exists(), "Reconcile unexpectedly published a Sidecar"
    reconcile_backup = Path(terminal["last_reconciliation"]["backup"])
    assert reconcile_backup.is_file(), "Reconcile did not retain its durable before-image backup"
    backup_raw = reconcile_backup.read_bytes()
    backup = whitelist_api._read_private_json(
        reconcile_backup, "Client Whitelist Reconcile concurrency test backup"
    )
    assert backup["previous_lifecycle_state"]["state_sha256"] == preview["state_sha256"]
    assert backup_raw == reconcile_backup.read_bytes()
print("Agent 11 C-06 Recovery-vs-successful-Reconcile end-to-end subprocess test passed.")


# C-07: two independent Recovery interpreters preview the same interrupted
# transaction, meet at an IPC barrier, then race to claim its recovery lease.
# Exactly one may commit the rollback; the other must reject its stale preview.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    api_path = api_state(root)
    panel = FakePanel()
    state_path = root / "routing" / "lifecycle.json"
    sidecar_path = root / "routing" / "sidecar.json"
    panel_path = root / "routing" / "fake-panel.json"
    backup_dir = root / "routing" / "backups"
    original_panel = copy.deepcopy(panel.templates)
    live, before, after, journal = write_interrupted_state(
        state_path, panel, operation="APPLY", sidecar_path=sidecar_path
    )
    panel_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    panel_path.parent.chmod(0o700)
    panel_path.write_text(json.dumps(panel.templates), encoding="utf-8")
    panel_path.chmod(0o600)
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    original_raw = panel_path.read_bytes()
    expected_panel_raw = json.dumps(original_panel, ensure_ascii=False).encode("utf-8")
    backup_path = Path(journal["backup"])
    backup_raw = backup_path.read_bytes()

    ready_pairs = [os.pipe(), os.pipe()]
    release_pairs = [os.pipe(), os.pipe()]
    processes = []
    results = []
    for index in range(2):
        ready_read, ready_write = ready_pairs[index]
        release_read, release_write = release_pairs[index]
        result_path = root / f"parallel-recovery-{index}.json"
        args = [
            sys.executable, "-c", persistent_transaction_child, str(ROOT / "lib"),
            str(api_path), str(state_path), str(panel_path), str(sidecar_path),
            str(backup_dir), str(artifact_path), str(overrides_path),
            str(provider_path), str(result_path), "recover-barrier", "0",
            str(ready_write), str(release_read),
        ]
        process = subprocess.Popen(
            args, pass_fds=(ready_write, release_read), close_fds=True
        )
        os.close(ready_write)
        os.close(release_read)
        processes.append(process)
        results.append(result_path)

    for index in range(2):
        assert os.read(ready_pairs[index][0], 1) == b"P", (
            f"C-07 Recovery {index} did not finish its read-only preview barrier"
        )
    for index in range(2):
        os.write(release_pairs[index][1], b"R")
        os.close(release_pairs[index][1])

    statuses = []
    for process in processes:
        try:
            statuses.append(process.wait(timeout=45))
        except subprocess.TimeoutExpired:
            for child in processes:
                child.kill()
            for child in processes:
                child.wait(timeout=5)
            raise AssertionError("C-07 parallel Recovery processes did not terminate")
    for fd, _ in ready_pairs:
        os.close(fd)

    outcomes = [json.loads(path.read_text(encoding="utf-8")) for path in results]
    assert statuses == [0, 0], statuses
    assert sum(1 for item in outcomes if item.get("status") == "STALE") == 1, outcomes
    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "OFF" and "transaction_journal" not in terminal
    assert json.loads(panel_path.read_text(encoding="utf-8")) == original_panel
    assert panel_path.read_bytes() == expected_panel_raw, "parallel Recovery did not restore exact file-backed Panel bytes"
    assert not sidecar_path.exists(), "parallel Recovery published an uncommitted Sidecar"
    archives = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in Path(str(state_path) + ".transactions").glob("*.json")
    ]
    assert len(archives) == 1 and archives[0]["phase"] == "ROLLED_BACK", archives
    assert backup_path.is_file() and backup_path.read_bytes() == backup_raw
print("Agent 11 C-07 parallel Recovery stale-preview exclusion test passed.")


# Agent 11 / C-08 supplemental: an fstat failure while validating the second
# opened directory must close that just-opened descriptor and every earlier
# descriptor without acquiring any flock. A fresh process must then acquire
# the same ordered pair normally.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    first = root / "state"
    second = root / "sidecar"
    first.mkdir(mode=0o700)
    second.mkdir(mode=0o700)
    first.chmod(0o700)
    second.chmod(0o700)

    real_open = whitelist_candidate.os.open
    real_fstat = whitelist_candidate.os.fstat
    real_flock = whitelist_candidate.fcntl.flock
    opened_descriptors = []
    fstat_calls = {"count": 0}
    flock_calls = {"count": 0}

    def tracked_open(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        if flags & getattr(os, "O_DIRECTORY", 0):
            opened_descriptors.append(descriptor)
        return descriptor

    def fail_second_directory_fstat(descriptor):
        if descriptor in opened_descriptors:
            fstat_calls["count"] += 1
            if fstat_calls["count"] == 2:
                raise OSError(5, "injected fstat failure for second directory")
        return real_fstat(descriptor)

    def track_flock(descriptor, operation):
        if operation & whitelist_candidate.fcntl.LOCK_EX:
            flock_calls["count"] += 1
        return real_flock(descriptor, operation)

    whitelist_candidate.os.open = tracked_open
    whitelist_candidate.os.fstat = fail_second_directory_fstat
    whitelist_candidate.fcntl.flock = track_flock
    try:
        try:
            with whitelist_candidate.ordered_directory_lease((first, second)):
                raise AssertionError("lease body ran after injected second-directory fstat failure")
        except whitelist_candidate.CandidateError:
            pass
        else:
            raise AssertionError("fstat failure during directory acquisition was not propagated")
    finally:
        whitelist_candidate.os.open = real_open
        whitelist_candidate.os.fstat = real_fstat
        whitelist_candidate.fcntl.flock = real_flock

    assert fstat_calls["count"] == 2, fstat_calls
    assert flock_calls["count"] == 0, flock_calls
    assert len(opened_descriptors) == 2, opened_descriptors
    for descriptor in opened_descriptors:
        try:
            real_fstat(descriptor)
        except OSError:
            continue
        raise AssertionError(f"directory descriptor {descriptor} leaked after fstat failure")

    marker = root / "reacquired-after-fstat-fault"
    child_code = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
first, second, marker = map(Path, sys.argv[2:5])
with ordered_directory_lease((second, first)):
    marker.write_text("acquired", encoding="utf-8")
"""
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(ROOT / "lib"), str(first), str(second), str(marker)],
        close_fds=True,
    )
    try:
        assert child.wait(timeout=15) == 0, "fresh process could not acquire after fstat failure"
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        raise AssertionError("fstat acquisition failure left a directory lock held")
    assert marker.read_text(encoding="utf-8") == "acquired"

print("Agent 11 C-08 fstat-failure descriptor cleanup test passed.")


# Agent 11 / C-12 supplemental: cancellation represented by KeyboardInterrupt
# after the full lease has been yielded must close every directory descriptor
# and release the entire lease. A new interpreter must acquire it successfully.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    first = root / "state"
    second = root / "sidecar"
    first.mkdir(mode=0o700)
    second.mkdir(mode=0o700)
    first.chmod(0o700)
    second.chmod(0o700)

    try:
        with whitelist_candidate.ordered_directory_lease((first, second)):
            raise KeyboardInterrupt("injected cancellation during lifecycle lease")
    except KeyboardInterrupt as exc:
        assert "injected cancellation" in str(exc)
    else:
        raise AssertionError("injected lease cancellation was not propagated")

    marker = root / "reacquired-after-cancellation"
    child_code = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routing.client_whitelist_candidate import ordered_directory_lease
first, second, marker = map(Path, sys.argv[2:5])
with ordered_directory_lease((first, second)):
    marker.write_text("acquired", encoding="utf-8")
"""
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(ROOT / "lib"), str(first), str(second), str(marker)],
        close_fds=True,
    )
    try:
        assert child.wait(timeout=15) == 0, "fresh process could not acquire after cancellation"
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)
        raise AssertionError("cancellation after full acquisition leaked a lease")
    assert marker.read_text(encoding="utf-8") == "acquired"

print("Agent 11 C-12 cancellation-after-full-acquisition cleanup test passed.")


# N2 regression: failed UPDATE compensation must not restore ACTIVE while a
# newly selected format remains patched outside the previous lifecycle state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_path = api_state(root)
    panel = FakePanel()
    sidecar_path = root / "routing" / "sidecar.json"
    state_path = root / "routing" / "lifecycle.json"
    backup_dir = root / "routing" / "backups"
    artifact_path, overrides_path, provider_path = recovery_artifact_fixture(root)
    host_state = root / "state" / "host-inspector.json"
    selectors = root / "state" / "selectors.json"
    initial_formats = list(whitelist_api.FORMATS[:2])

    _credentials, initial_plan = lifecycle._panel_and_plan(
        artifact_path, initial_formats,
        client_whitelist_state_file=api_path,
        host_inspector_state_file=host_state,
        selectors_file=selectors,
        sidecar_file=sidecar_path,
        template_api_call_fn=panel,
        overrides_path=overrides_path,
        provider_config_path=provider_path,
        enforce_current_sources=False,
    )
    initial_result = lifecycle.enable_or_update(
        artifact_path,
        confirmed=True,
        expected_plan_fingerprint=initial_plan.summary()["plan_sha256"],
        formats_override=initial_formats,
        client_whitelist_state_file=api_path,
        host_inspector_state_file=host_state,
        selectors_file=selectors,
        sidecar_file=sidecar_path,
        backup_dir=backup_dir,
        state_file=state_path,
        template_api_call_fn=panel,
        overrides_path=overrides_path,
        provider_config_path=provider_path,
        enforce_current_sources=False,
    )
    assert initial_result["status"] == "ACTIVE"
    panel_before_update = copy.deepcopy(panel.templates)
    old_state = lifecycle._load_state(state_path)
    old_uuids = {item["uuid"] for item in old_state["templates"]}
    new_uuids = set(panel.templates) - old_uuids
    assert len(new_uuids) == 3

    new_patch_calls = {"count": 0}
    def fail_new_template_compensation(_panel, method, path, body=None):
        if method == "PATCH" and path == whitelist_api.TEMPLATE_LIST_PATH and body["uuid"] in new_uuids:
            new_patch_calls["count"] += 1
            if new_patch_calls["count"] in {2, 3}:
                raise RuntimeError("injected new-format apply/compensation failure")
        return panel(_panel, method, path, body)

    _credentials, update_plan = lifecycle._panel_and_plan(
        artifact_path, list(whitelist_api.FORMATS),
        client_whitelist_state_file=api_path,
        host_inspector_state_file=host_state,
        selectors_file=selectors,
        sidecar_file=sidecar_path,
        template_api_call_fn=fail_new_template_compensation,
        overrides_path=overrides_path,
        provider_config_path=provider_path,
        enforce_current_sources=False,
    )
    try:
        lifecycle.enable_all_formats(
            artifact_path,
            confirmed=True,
            expected_plan_fingerprint=update_plan.summary()["plan_sha256"],
            client_whitelist_state_file=api_path,
            host_inspector_state_file=host_state,
            selectors_file=selectors,
            sidecar_file=sidecar_path,
            backup_dir=backup_dir,
            state_file=state_path,
            template_api_call_fn=fail_new_template_compensation,
            overrides_path=overrides_path,
            provider_config_path=provider_path,
            enforce_current_sources=False,
        )
    except lifecycle.ClientWhitelistLifecycleError:
        pass
    else:
        raise AssertionError("fault-injected UPDATE unexpectedly succeeded")

    interrupted = lifecycle._load_state(state_path)
    assert interrupted["status"] == "RECOVERY_REQUIRED", interrupted["status"]
    assert interrupted.get("transaction_journal"), "incomplete UPDATE lost its recovery journal"
    assert set(interrupted["formats"]) == set(whitelist_api.FORMATS)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=fail_new_template_compensation,
    )
    assert preview["can_recover"], preview
    recovered = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=preview["transaction_id"],
        client_whitelist_state_file=api_path,
        sidecar_file=sidecar_path,
        state_file=state_path,
        template_api_call_fn=fail_new_template_compensation,
    )
    assert recovered["status"] == "ACTIVE", recovered
    terminal = lifecycle._load_state(state_path)
    assert terminal["status"] == "ACTIVE"
    assert terminal["formats"] == initial_formats
    assert panel.templates == panel_before_update
print("N2 newly-added-format UPDATE compensation and recovery regression passed.")



# TR-1: private JSON publication must stay pinned to the opened parent inode.
with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
    root = Path(tmp)
    parent = root / "state"
    moved_parent = root / "state-original"
    swapped_parent = root / "state-swapped"
    parent.mkdir(mode=0o700)
    swapped_parent.mkdir(mode=0o700)
    target = parent / "lifecycle.json"
    original_open = whitelist_api.os.open
    swapped = {"done": False}

    def swap_parent_after_open(file, flags, *args, **kwargs):
        fd = original_open(file, flags, *args, **kwargs)
        if (
            not swapped["done"]
            and Path(file) == parent
            and flags & getattr(os, "O_DIRECTORY", 0)
        ):
            os.rename(parent, moved_parent)
            os.symlink(swapped_parent, parent)
            swapped["done"] = True
        return fd

    whitelist_api.os.open = swap_parent_after_open
    try:
        try:
            whitelist_api._atomic_private_json(target, {"schema_version": 1, "status": "ACTIVE"})
        except whitelist_api.WhitelistAPIError:
            pass
        else:
            raise AssertionError("private JSON writer followed a swapped parent directory")
    finally:
        whitelist_api.os.open = original_open
    assert swapped["done"]
    assert not (swapped_parent / "lifecycle.json").exists()
    assert not (moved_parent / "lifecycle.json").exists()
    assert not list(moved_parent.glob("*.tmp"))
print("TR-1 private JSON parent-inode substitution regression passed.")

# TR-2: removing lifecycle state must fsync the containing directory.
with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
    state_dir = Path(tmp) / "state"
    state_dir.mkdir(mode=0o700)
    state_file = state_dir / "lifecycle.json"
    state_file.write_text('{"status":"OFF"}\n', encoding="utf-8")
    state_file.chmod(0o600)
    original_fsync = whitelist_api._fsync_directory_fd
    fsynced = []

    def record_directory_fsync(fd):
        info = os.fstat(fd)
        assert stat.S_ISDIR(info.st_mode)
        fsynced.append((info.st_dev, info.st_ino))
        original_fsync(fd)

    whitelist_api._fsync_directory_fd = record_directory_fsync
    try:
        lifecycle._remove_state(state_file)
    finally:
        whitelist_api._fsync_directory_fd = original_fsync
    assert not state_file.exists()
    assert fsynced == [(state_dir.stat().st_dev, state_dir.stat().st_ino)]
print("TR-2 lifecycle-state unlink directory-fsync regression passed.")
