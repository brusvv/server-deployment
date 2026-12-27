#!/usr/bin/env python3
"""Mocked Remnawave API tests for Client Whitelist discovery and apply."""
from __future__ import annotations

import base64
import copy
import json
import hashlib
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import subprocess
import signal
import sys
import tempfile
import threading
import time
import uuid as uuidlib

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import remnawave_api  # noqa: E402
import routing.whitelist.api as whitelist_api  # noqa: E402
import routing.whitelist.dlc as dlc_module  # noqa: E402
from routing.common.models import NetworkRule  # noqa: E402
from routing import client_whitelist_lifecycle as lifecycle  # noqa: E402
from routing.whitelist.api import (  # noqa: E402
    DEFAULT_BACKUP_DIR,
    DiscoveredTemplate,
    FORMATS,
    TEMPLATE_LIST_PATH,
    WhitelistAPIError,
    TemplateOperation,
    _rollback,
    _render_payload,
    apply_client_whitelist as _api_apply_client_whitelist,
    configure_template_selectors_interactive,
    discover_templates,
    list_template_candidates,
    inspect_xray_template,
    inspect_xray_template_host_binding,
    load_template_selectors,
    load_xray_proxy_tag,
    preview_client_whitelist as _api_preview_client_whitelist,
    _operator_text,
)
from routing.whitelist.dlc import (  # noqa: E402
    ExpandedClientList,
    load_generated_expansion,
    load_source_manifest,
    validate_ru_zone_overlap,
    write_expansion,
    _selected_dlc_tags_sha256,
)


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


def private_file(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)


def write_apply_recovery_backup(root: Path, record: dict, sidecar: dict) -> Path:
    """Create the exact schema-v2 before-image required by synthetic APPLY journals."""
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
            "singbox_sidecar": sidecar,
            "singbox_sidecar_existed": False,
            "singbox_sidecar_raw_sha256": None,
            "singbox_sidecar_raw_bytes_b64": None,
        },
    )
    return backup


def source_fixture_paths(root: Path) -> tuple[Path, Path]:
    """Return private, absent-by-default operator/provider config paths."""
    fixture_dir = root / "source-config-fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fixture_dir.chmod(0o700)
    # Missing files intentionally mean no operator override/provider override.
    return fixture_dir / "operator-overrides.json", fixture_dir / "provider-config.json"


def load_test_manifest(root: Path) -> dict:
    overrides_path, provider_config_path = source_fixture_paths(root)
    return load_source_manifest(
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
    )


def load_test_expansion(path: Path, root: Path):
    overrides_path, provider_config_path = source_fixture_paths(root)
    calls = []
    original_loader = dlc_module.load_source_manifest

    def tracked_loader(*args, **kwargs):
        calls.append((Path(kwargs["overrides_path"]), Path(kwargs["provider_config_path"])))
        return original_loader(*args, **kwargs)

    dlc_module.load_source_manifest = tracked_loader
    try:
        result = load_generated_expansion(
            path,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
        )
    finally:
        dlc_module.load_source_manifest = original_loader
    assert calls == [(overrides_path, provider_config_path)], (
        "manifest loading and provenance verification must use the same test fixture paths"
    )
    assert all("/var/lib/server-deployment" not in str(item) for item in calls[0])
    return result


def write_test_expansion(path: Path, expanded: ExpandedClientList, root: Path) -> str:
    """Publish using the same private source fixtures and manifest as build_artifact."""
    overrides_path, _ = source_fixture_paths(root)
    expected_manifest = load_test_manifest(root)
    return write_expansion(
        path,
        expanded,
        overrides_path=overrides_path,
        expected_manifest=expected_manifest,
    )


def assert_fixture_provenance(root: Path, callback):
    """Fail closed unless manifest and provenance use this test's exact fixtures."""
    overrides_path, provider_config_path = source_fixture_paths(root)
    calls = []
    original_loader = dlc_module.load_source_manifest

    def tracked_loader(*args, **kwargs):
        calls.append((Path(kwargs["overrides_path"]), Path(kwargs["provider_config_path"])))
        return original_loader(*args, **kwargs)

    dlc_module.load_source_manifest = tracked_loader
    try:
        result = callback(overrides_path, provider_config_path)
    finally:
        dlc_module.load_source_manifest = original_loader
    assert calls and all(
        call == (overrides_path, provider_config_path) for call in calls
    ), (
        "every API manifest/provenance read must reuse the exact test fixture paths; "
        f"observed {calls!r}"
    )
    assert all(
        "/var/lib/server-deployment" not in str(item)
        for call in calls for item in call
    ), "test API unexpectedly used production source configuration"
    return result


def preview_client_whitelist(expanded_list_path, **kwargs):
    root = Path(expanded_list_path).parent.parent
    return assert_fixture_provenance(
        root,
        lambda overrides, provider: _api_preview_client_whitelist(
            expanded_list_path,
            overrides_path=overrides,
            provider_config_path=provider,
            **kwargs,
        ),
    )


def apply_client_whitelist(expanded_list_path, **kwargs):
    root = Path(expanded_list_path).parent.parent
    overrides, provider = source_fixture_paths(root)
    if kwargs.get("confirmed") is not True:
        # The API must reject before loading the artifact; still provide explicit
        # fixture paths so even this early path cannot fall back to production.
        return _api_apply_client_whitelist(
            expanded_list_path,
            overrides_path=overrides,
            provider_config_path=provider,
            **kwargs,
        )
    return assert_fixture_provenance(
        root,
        lambda fixture_overrides, fixture_provider: _api_apply_client_whitelist(
            expanded_list_path,
            overrides_path=fixture_overrides,
            provider_config_path=fixture_provider,
            **kwargs,
        ),
    )


def enable_test_lifecycle(root: Path, expanded_list_path, **kwargs):
    overrides, provider = source_fixture_paths(root)
    original_loader = lifecycle.whitelist_api.load_generated_expansion

    def fixture_loader(path, **loader_kwargs):
        observed_overrides = Path(loader_kwargs.pop("overrides_path", overrides))
        observed_provider = Path(loader_kwargs.pop("provider_config_path", provider))
        assert observed_overrides == overrides, observed_overrides
        assert observed_provider == provider, observed_provider
        return original_loader(
            path,
            overrides_path=overrides,
            provider_config_path=provider,
            **loader_kwargs,
        )

    def run(_overrides, _provider):
        lifecycle.whitelist_api.load_generated_expansion = fixture_loader
        try:
            return lifecycle.enable_all_formats(
                expanded_list_path,
                overrides_path=_overrides,
                provider_config_path=_provider,
                **kwargs,
            )
        finally:
            lifecycle.whitelist_api.load_generated_expansion = original_loader

    return assert_fixture_provenance(root, run)


def build_artifact(root: Path) -> Path:
    overrides_path, provider_config_path = source_fixture_paths(root)
    manifest = load_source_manifest(
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
    )

    # Build a deterministic, disjoint RU-zone fixture. The test validates the
    # actual overlap logic before writing the trusted source sidecar.
    ru_zone = root / "ru.zone"
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, 1101)
    ]
    ru_zone.write_text("\n".join(rows) + "\n", encoding="utf-8")
    ru_meta = validate_ru_zone_overlap(
        [
            NetworkRule(__import__("ipaddress").ip_network(token))
            for token in manifest["client_whitelist"]["extra_cidrs"]
        ],
        ru_zone,
        minimum_records=1000,
    )
    # These are fixture-local measured counts, not guide baselines.
    expected = {
        "dlc_suffix_domains": 3,
        "combined_suffix_domains": 4,
        "exact_domains": 1,
        "total_domains": 5,
        "cidrs": len(manifest["client_whitelist"]["extra_cidrs"]),
    }
    networks = tuple(sorted(
        f"198.18.{index}.0/24" for index in range(expected["cidrs"])
    ))
    artifact = ExpandedClientList(
        suffix_domains=tuple(
            f"suffix-{index:04d}.domain.invalid"
            for index in range(expected["combined_suffix_domains"])
        ),
        exact_domains=tuple(
            "host.suffix-0000.domain.invalid" if index == 0 else f"exact-{index:04d}.other.invalid"
            for index in range(expected["exact_domains"])
        ),
        networks=networks,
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
    write_expansion(output, artifact, overrides_path=overrides_path, expected_manifest=manifest)
    # The source inventory intentionally retains a full:host entry even when
    # it is already covered by a broader domain:suffix entry.
    loaded = load_test_expansion(output, root)
    assert len(loaded.suffix_domains) == expected["combined_suffix_domains"]
    assert len(loaded.exact_domains) == expected["exact_domains"]
    assert "host.suffix-0000.domain.invalid" in loaded.exact_domains
    return output


def make_yaml_template(kind: str) -> dict:
    raw = f"""# {kind} template
mode: global
proxy-groups:
  - name: "→ Remnawave"
    type: select
    proxies: [node-a]
rules:
  - RULE-SET,operator,DIRECT
  - MATCH,DIRECT
"""
    return {
        "encodedTemplateYaml": base64.b64encode(raw.encode("utf-8")).decode("ascii")
    }


def make_templates():
    templates = {}
    definitions = [
        ("xray", "XRAY_JSON", {
            "templateJson": {
                "routing": {"rules": []},
                "outbounds": [
                    {"tag": "custom-vless-out", "protocol": "vless", "settings": {"vnext": []}}
                ],
            }
        }),
        ("singbox", "SINGBOX", {
            "templateJson": {
                "outbounds": [{"type": "vless", "tag": "→ Remnawave"}],
                "route": {"rules": [], "final": "direct"},
            }
        }),
        ("mihomo", "MIHOMO", make_yaml_template("mihomo")),
        ("stash", "STASH", make_yaml_template("stash")),
        ("clash", "CLASH", make_yaml_template("clash")),
    ]
    listing = []
    for fmt, template_type, contents in definitions:
        template_uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "server-deployment-test/" + fmt))
        template = {
            "uuid": template_uuid,
            "name": f"Test {fmt.title()} Template",
            "templateType": template_type,
            "viewPosition": len(listing),
            **copy.deepcopy(contents),
        }
        templates[template_uuid] = template
        listing.append({
            "uuid": template_uuid,
            "name": template["name"],
            "templateType": template_type,
            "viewPosition": template["viewPosition"],
        })
    return templates, listing


class FakePanel:
    def __init__(self):
        self.templates, self.listing = make_templates()
        self.calls = []
        self.fail_after_commit_uuid = None
        self.fail_after_commit_used = False
        self.concurrent_change_uuid = None
        self.concurrent_change_used = False
        self.template_get_counts = {}
        self.rollback_fail_uuid = None
        self.rollback_get_fail_uuid = None
        self.rollback_get_fail_used = False
        self.operator_change_after_commit_uuid = None
        self.operator_change_after_commit_payload = None
        self.operator_change_after_commit_used = False
        self.sidecar_mutation_fn = None
        self.sidecar_mutation_used = False
        self.hosts = []

    def __call__(self, panel, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if method == "GET" and path == "/api/config-profiles":
            return {"configProfiles": []}
        if method == "GET" and path == "/api/hosts":
            return copy.deepcopy(self.hosts)
        if method == "GET" and path == TEMPLATE_LIST_PATH:
            return {"total": len(self.listing), "templates": copy.deepcopy(self.listing)}
        if method == "GET" and path.startswith(TEMPLATE_LIST_PATH + "/"):
            template_uuid = path.rsplit("/", 1)[1]
            self.template_get_counts[template_uuid] = (
                self.template_get_counts.get(template_uuid, 0) + 1
            )
            if (
                self.rollback_get_fail_uuid == template_uuid
                and not self.rollback_get_fail_used
            ):
                self.rollback_get_fail_used = True
                raise remnawave_api.RemnawaveAPIError(
                    "simulated Panel GET failure during Client Whitelist compensation"
                )
            current = copy.deepcopy(self.templates[template_uuid])
            if (
                self.concurrent_change_uuid == template_uuid
                and self.template_get_counts[template_uuid] >= 2
                and not self.concurrent_change_used
            ):
                self.concurrent_change_used = True
                field = "templateJson" if "templateJson" in current else "encodedTemplateYaml"
                current[field] = {"concurrent": "operator-edit"} if field == "templateJson" else "Y29uY3VycmVudA=="
                return current
            return current
        if method == "PATCH" and path == TEMPLATE_LIST_PATH:
            if not isinstance(body, dict) or not isinstance(body.get("uuid"), str):
                raise AssertionError("PATCH body must contain uuid")
            template_uuid = body["uuid"]
            if self.rollback_fail_uuid == template_uuid and self.fail_after_commit_used:
                raise remnawave_api.RemnawaveAPIError("simulated rollback failure")
            self.templates[template_uuid].update(
                {key: copy.deepcopy(value) for key, value in body.items() if key != "uuid"}
            )
            if self.sidecar_mutation_fn is not None and not self.sidecar_mutation_used:
                self.sidecar_mutation_used = True
                self.sidecar_mutation_fn()
            if (
                template_uuid == self.fail_after_commit_uuid
                and not self.fail_after_commit_used
            ):
                self.fail_after_commit_used = True
                if (
                    self.operator_change_after_commit_uuid == template_uuid
                    and self.operator_change_after_commit_payload is not None
                ):
                    field = "templateJson" if "templateJson" in self.templates[template_uuid] else "encodedTemplateYaml"
                    self.templates[template_uuid][field] = copy.deepcopy(
                        self.operator_change_after_commit_payload
                    )
                    self.operator_change_after_commit_used = True
                raise remnawave_api.RemnawaveAPIError("simulated timeout after Panel commit")
            return {"updated": True}
        raise AssertionError((method, path, body))


def setup_state(root: Path) -> Path:
    # Lifecycle resource locks are production-scoped by default under
    # /var/lib/server-deployment. Keep every mocked API/lifecycle test inside
    # its own private TemporaryDirectory so an unprivileged CI runner never
    # touches the host service state directory.
    os.environ["SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT"] = str(
        root / ".client-whitelist-resource-locks"
    )
    state = root / "state" / "remnawave" / "api.json"
    remnawave_api.save_config(
        {
            "url": "http://127.0.0.1:3000",
            "token": "test-token-not-a-real-secret",
            "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440000",
            "consumers": ["subscription-templates"],
            "scopes": [
                "subscription-template:list",
                "subscription-template:get",
                "subscription-template:update",
            ],
        },
        state,
    )
    return state


def setup_host_inspector_state(root: Path) -> Path:
    state = root / "state" / "remnawave" / "client-host-inspector-api.json"
    remnawave_api.save_config(
        {
            "url": "http://127.0.0.1:3000",
            "token": "host-inspector-test-token",
            "tokenSource": "server-deployment",
            "tokenUuid": "550e8400-e29b-41d4-a716-446655440001",
            "consumers": ["client-host-inspector"],
            "scopes": ["hosts:list"],
        },
        state,
    )
    return state


def _make_selector_file(root: Path, overrides: dict[str, str | None]) -> Path:
    path = root / "state" / "routing" / "template-selectors.json"
    document = {
        "schema_version": 1,
        "templates": {fmt: None for fmt in FORMATS},
        "xray_proxy_tag": "custom-vless-out",
    }
    document["templates"].update(overrides)
    private_file(path, document)
    return path


# Private sidecar filesystem safety matrix: symlink, hardlink, owner,
# file mode, directory mode, file fsync, directory fsync and atomic replace.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    sidecar = root / "state" / "routing" / "sidecar.json"
    sidecar.parent.mkdir(parents=True, mode=0o700)
    sidecar.parent.chmod(0o700)
    payload = {"schema_version": 1, "templates": {}}
    whitelist_api._atomic_private_json(sidecar, payload)
    original_bytes = sidecar.read_bytes()

    linked = sidecar.with_name("sidecar-hardlink.json")
    os.link(sidecar, linked)
    raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, sidecar)
    linked.unlink()
    assert whitelist_api.load_singbox_sidecar(sidecar) == payload

    symlink = sidecar.with_name("sidecar-symlink.json")
    symlink.symlink_to(sidecar)
    raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, symlink)
    symlink.unlink()

    sidecar.chmod(0o644)
    raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, sidecar)
    sidecar.chmod(0o600)
    sidecar.parent.chmod(0o755)
    raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, sidecar)
    sidecar.parent.chmod(0o700)

    real_lstat = Path.lstat

    def wrong_file_owner(path_obj, *args, **kwargs):
        info = real_lstat(path_obj, *args, **kwargs)
        if path_obj == sidecar:
            return SimpleNamespace(
                st_mode=info.st_mode, st_uid=os.geteuid() + 1,
                st_nlink=info.st_nlink,
            )
        return info

    Path.lstat = wrong_file_owner
    try:
        raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, sidecar)
    finally:
        Path.lstat = real_lstat

    real_stat = Path.stat

    def wrong_parent_owner(path_obj, *args, **kwargs):
        info = real_stat(path_obj, *args, **kwargs)
        if path_obj == sidecar.parent:
            return SimpleNamespace(
                st_mode=info.st_mode, st_uid=os.geteuid() + 1,
                st_nlink=info.st_nlink,
            )
        return info

    Path.stat = wrong_parent_owner
    try:
        raises(WhitelistAPIError, whitelist_api.load_singbox_sidecar, sidecar)
    finally:
        Path.stat = real_stat

    # A file-fsync failure happens before replace: the committed file remains
    # the exact old file and the write raises.
    real_fsync = os.fsync
    fsync_calls = {"count": 0}

    def fail_file_fsync(fd):
        fsync_calls["count"] += 1
        if fsync_calls["count"] == 1:
            raise OSError("injected temp-file fsync failure")
        return real_fsync(fd)

    os.fsync = fail_file_fsync
    try:
        raises(OSError, whitelist_api._atomic_private_json, sidecar, {
            "schema_version": 1, "templates": {"550e8400-e29b-41d4-a716-446655440002": []}
        })
    finally:
        os.fsync = real_fsync
    assert sidecar.read_bytes() == original_bytes

    # A directory-fsync failure is after atomic replacement: the new image may
    # be visible, but the writer must report the durability failure.
    fsync_calls = {"count": 0}

    def fail_directory_fsync(fd):
        fsync_calls["count"] += 1
        if fsync_calls["count"] == 2:
            raise OSError("injected directory fsync failure")
        return real_fsync(fd)

    os.fsync = fail_directory_fsync
    try:
        raises(OSError, whitelist_api._atomic_private_json, sidecar, {
            "schema_version": 1, "templates": {"550e8400-e29b-41d4-a716-446655440002": []}
        })
    finally:
        os.fsync = real_fsync
    assert whitelist_api.load_singbox_sidecar(sidecar) == {
        "schema_version": 1, "templates": {"550e8400-e29b-41d4-a716-446655440002": []}
    }

    # Atomic replace failure occurs before publication and leaves the target
    # bytes intact.
    before_replace = sidecar.read_bytes()
    real_replace = os.replace

    def fail_replace(source, destination, *args, **kwargs):
        destination_path = Path(destination)
        if destination_path == sidecar or (
            destination_path.name == sidecar.name and kwargs.get("dst_dir_fd") is not None
        ):
            raise OSError("injected atomic replace failure")
        return real_replace(source, destination, *args, **kwargs)

    os.replace = fail_replace
    try:
        raises(OSError, whitelist_api._atomic_private_json, sidecar, payload)
    finally:
        os.replace = real_replace
    assert sidecar.read_bytes() == before_replace


# Exact raw-byte sidecar provenance: whitespace, key order, final newline and
# UTF-8 encoding all participate in the transaction identity and restoration.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    sidecar = root / "state" / "routing" / "sidecar.json"
    sidecar.parent.mkdir(parents=True, mode=0o700)
    sidecar.parent.chmod(0o700)
    template_uuid = "550e8400-e29b-41d4-a716-446655440099"
    payload = {
        "schema_version": 1,
        "templates": {
            template_uuid: [{"tag": "proxy", "remark": "café λ"}],
        },
    }
    raw_before = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    raw_key_order = (
        '{"templates":{"' + template_uuid
        + '":[{"remark":"café λ","tag":"proxy"}]},"schema_version":1}'
    ).encode("utf-8")
    raw_whitespace = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + " \n"
    ).encode("utf-8")
    raw_no_newline = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    assert json.loads(raw_before) == json.loads(raw_key_order) == json.loads(raw_whitespace) == json.loads(raw_no_newline) == payload
    raw_variants = {raw_before, raw_key_order, raw_whitespace, raw_no_newline}
    assert len(raw_variants) == 4
    raw_digests = {whitelist_api._raw_sha256(value) for value in raw_variants}
    assert len(raw_digests) == 4

    # Absent -> PRESENT publishes the exact byte string, not a JSON re-encoding.
    published_sha = whitelist_api._atomic_private_bytes(
        sidecar, raw_before,
        expected_current_exists=False,
        expected_current_sha256=None,
    )
    assert published_sha == whitelist_api._raw_sha256(raw_before)
    exists, observed = whitelist_api._read_sidecar_raw(sidecar)
    assert exists and observed == raw_before
    assert whitelist_api.load_singbox_sidecar(sidecar) == payload

    # Replacement is conditional on the exact previous raw SHA and preserves
    # every byte of the new after-image, including its non-ASCII UTF-8 bytes.
    after_sha = whitelist_api._atomic_private_bytes(
        sidecar, raw_key_order,
        expected_current_exists=True,
        expected_current_sha256=whitelist_api._raw_sha256(raw_before),
    )
    assert after_sha == whitelist_api._raw_sha256(raw_key_order)
    assert sidecar.read_bytes() == raw_key_order

    # The backup/journal before-image is restored byte-for-byte, not by dumping
    # the parsed JSON object (which would alter whitespace and key order).
    whitelist_api._restore_sidecar_bytes(
        sidecar,
        raw_before,
        existed_before=True,
        expected_current_exists=True,
        expected_current_sha256=whitelist_api._raw_sha256(raw_key_order),
    )
    assert sidecar.read_bytes() == raw_before

    # A corrupt raw backup is rejected before the existing sidecar is changed.
    raises(
        WhitelistAPIError,
        whitelist_api._restore_sidecar_bytes,
        sidecar,
        b'{"schema_version":1,"templates":',
        existed_before=True,
        expected_current_exists=True,
        expected_current_sha256=whitelist_api._raw_sha256(raw_before),
    )
    assert sidecar.read_bytes() == raw_before

    # PRESENT -> ABSENT is a compare/exchange removal; ABSENT -> PRESENT uses
    # no-replace semantics and restores the exact original bytes.
    original_directory_fsync = whitelist_api._fsync_directory_fd
    directory_fsyncs = []
    def record_directory_fsync(directory_fd):
        info = os.fstat(directory_fd)
        assert stat.S_ISDIR(info.st_mode)
        directory_fsyncs.append((info.st_dev, info.st_ino))
        original_directory_fsync(directory_fd)
    whitelist_api._fsync_directory_fd = record_directory_fsync
    try:
        whitelist_api._restore_sidecar_bytes(
            sidecar,
            None,
            existed_before=False,
            expected_current_exists=True,
            expected_current_sha256=whitelist_api._raw_sha256(raw_before),
        )
    finally:
        whitelist_api._fsync_directory_fd = original_directory_fsync
    assert not sidecar.exists()
    assert len(directory_fsyncs) == 2, directory_fsyncs
    whitelist_api._restore_sidecar_bytes(
        sidecar,
        raw_before,
        existed_before=True,
        expected_current_exists=False,
        expected_current_sha256=None,
    )
    assert sidecar.read_bytes() == raw_before

    # An external replacement between optimistic read and atomic exchange is
    # captured, classified THIRD, then returned to the live path byte-exactly.
    third_payload = {
        "schema_version": 1,
        "templates": {
            template_uuid: [{"tag": "operator", "remark": "external writer"}],
        },
    }
    third_raw = (json.dumps(third_payload, ensure_ascii=False) + "\n").encode("utf-8")
    third_stage = sidecar.with_name("third-party-stage.json")
    third_stage.write_bytes(third_raw)
    third_stage.chmod(0o600)
    real_renameat2_at = whitelist_api._renameat2_at
    injected = {"done": False}

    def replace_before_exchange(directory_fd, source, destination, flags):
        if flags == 2 and not injected["done"]:
            injected["done"] = True
            os.replace(third_stage, sidecar)
        return real_renameat2_at(directory_fd, source, destination, flags)

    whitelist_api._renameat2_at = replace_before_exchange
    try:
        raises(
            WhitelistAPIError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw_key_order,
            expected_current_exists=True,
            expected_current_sha256=whitelist_api._raw_sha256(raw_before),
        )
    finally:
        whitelist_api._renameat2_at = real_renameat2_at
    assert injected["done"]
    assert sidecar.read_bytes() == third_raw
    assert whitelist_api.load_singbox_sidecar(sidecar) == third_payload

    # A concurrent creator wins RENAME_NOREPLACE and is never overwritten.
    sidecar.unlink()
    third_create_stage = sidecar.with_name("third-create-stage.json")
    third_create_stage.write_bytes(third_raw)
    third_create_stage.chmod(0o600)
    injected = {"done": False}

    def create_before_noreplace(directory_fd, source, destination, flags):
        if flags == 1 and not injected["done"]:
            injected["done"] = True
            os.replace(third_create_stage, sidecar)
        return real_renameat2_at(directory_fd, source, destination, flags)

    whitelist_api._renameat2_at = create_before_noreplace
    try:
        raises(
            FileExistsError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw_before,
            expected_current_exists=False,
            expected_current_sha256=None,
        )
    finally:
        whitelist_api._renameat2_at = real_renameat2_at
    assert injected["done"]
    assert sidecar.read_bytes() == third_raw


# TR-1: swapping the pathname after the directory is opened must not redirect
# Sidecar publication into the replacement directory.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    parent = root / "state"
    moved_parent = root / "state-original"
    swapped_parent = root / "state-swapped"
    parent.mkdir(mode=0o700)
    swapped_parent.mkdir(mode=0o700)
    sidecar = parent / "sidecar.json"
    payload = b'{"schema_version":1,"templates":{}}\n'
    real_renameat2_at = whitelist_api._renameat2_at
    swapped = {"done": False}

    def swap_parent_before_rename(directory_fd, source, destination, flags):
        if not swapped["done"]:
            os.rename(parent, moved_parent)
            os.symlink(swapped_parent, parent)
            swapped["done"] = True
        return real_renameat2_at(directory_fd, source, destination, flags)

    whitelist_api._renameat2_at = swap_parent_before_rename
    try:
        raises(
            WhitelistAPIError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            payload,
            expected_current_exists=False,
            expected_current_sha256=None,
        )
    finally:
        whitelist_api._renameat2_at = real_renameat2_at
    assert swapped["done"]
    assert (moved_parent / "sidecar.json").read_bytes() == payload
    assert not (swapped_parent / "sidecar.json").exists()
print("TR-1 descriptor-pinned Sidecar publication survives parent pathname substitution.")

# TR-5b: concurrent terminal archive publishers use create-only semantics;
# the second writer cannot silently replace the first writer's durable record.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    archive_dir = root / "transactions"
    archive_dir.mkdir(mode=0o700)
    archive_path = archive_dir / ("a" * 32 + ".json")
    payloads = [
        {"transaction_id": "a" * 32, "phase": "COMMITTED", "writer": "one"},
        {"transaction_id": "a" * 32, "phase": "COMMITTED", "writer": "two"},
    ]
    start_read, start_write = os.pipe()
    result_read, result_write = os.pipe()
    children = []
    try:
        for payload in payloads:
            pid = os.fork()
            if pid == 0:
                os.close(start_write)
                os.close(result_read)
                try:
                    os.read(start_read, 1)
                    whitelist_api._create_private_json_exclusive(archive_path, payload)
                    os.write(result_write, b"CREATED\n")
                    os._exit(0)
                except FileExistsError:
                    os.write(result_write, b"EXISTS\n")
                    os._exit(0)
                except BaseException as exc:
                    os.write(result_write, ("ERROR:" + repr(exc) + "\n").encode("utf-8"))
                    os._exit(1)
            children.append(pid)
        os.close(start_read)
        os.close(result_write)
        os.write(start_write, b"xx")
        os.close(start_write)
        output = bytearray()
        while True:
            chunk = os.read(result_read, 4096)
            if not chunk:
                break
            output.extend(chunk)
        os.close(result_read)
        statuses = [os.waitpid(pid, 0)[1] for pid in children]
        outcomes = output.decode("utf-8").splitlines()
        assert all(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0 for status in statuses), statuses
        assert sorted(outcomes) == ["CREATED", "EXISTS"], outcomes
        archived = whitelist_api._read_private_json(archive_path, "test terminal archive")
        assert archived in payloads, archived
    finally:
        pass

# Raw-byte writer durability failures: file fsync must fail before publication;
# directory fsync may fail after atomic publication, which remains classifiable
# from the durable journal intent. Missing renameat2 must never fall back to
# an unconditional replace.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    sidecar = root / "state" / "routing" / "sidecar.json"
    sidecar.parent.mkdir(parents=True, mode=0o700)
    sidecar.parent.chmod(0o700)
    payload = {
        "schema_version": 1,
        "templates": {
            "550e8400-e29b-41d4-a716-446655440099": [{"tag": "raw-writer-fsync"}]
        },
    }
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    real_fsync = os.fsync
    counter = {"calls": 0}

    def fail_raw_file_fsync(fd):
        counter["calls"] += 1
        if counter["calls"] == 1:
            raise OSError("injected raw sidecar file fsync failure")
        return real_fsync(fd)

    os.fsync = fail_raw_file_fsync
    try:
        raises(
            OSError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw,
            expected_current_exists=False,
            expected_current_sha256=None,
        )
    finally:
        os.fsync = real_fsync
    assert not sidecar.exists()
    assert not list(sidecar.parent.glob("." + sidecar.name + ".*"))

    # File fsync succeeds, RENAME_NOREPLACE publishes, parent fsync fails.
    # The caller must report failure; the exact published bytes remain visible
    # so a fresh process can classify AFTER against its durable intent.
    counter["calls"] = 0

    def fail_raw_directory_fsync(fd):
        counter["calls"] += 1
        if counter["calls"] == 2:
            raise OSError("injected raw sidecar directory fsync failure")
        return real_fsync(fd)

    os.fsync = fail_raw_directory_fsync
    try:
        raises(
            OSError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw,
            expected_current_exists=False,
            expected_current_sha256=None,
        )
    finally:
        os.fsync = real_fsync
    assert sidecar.read_bytes() == raw
    assert whitelist_api.load_singbox_sidecar(sidecar) == payload

    # Existing-file exchange directory-fsync failure: the exact after-image
    # is live, and the operation is still reported as a durability failure.
    after_payload = {
        "schema_version": 1,
        "templates": {
            "550e8400-e29b-41d4-a716-446655440099": [{"tag": "raw-after"}]
        },
    }
    raw_after = (json.dumps(after_payload, ensure_ascii=False) + "\n").encode("utf-8")
    counter["calls"] = 0
    os.fsync = fail_raw_directory_fsync
    try:
        raises(
            OSError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw_after,
            expected_current_exists=True,
            expected_current_sha256=whitelist_api._raw_sha256(raw),
        )
    finally:
        os.fsync = real_fsync
    assert sidecar.read_bytes() == raw_after
    assert whitelist_api.load_singbox_sidecar(sidecar) == after_payload

    # If renameat2 is unavailable, the writer refuses the operation. Neither
    # an absent destination nor an existing target is ever replaced using an
    # unconditional os.replace fallback.
    original_renameat2_at = whitelist_api._renameat2_at

    def unavailable_renameat2(*_args, **_kwargs):
        raise OSError(38, "Function not implemented: renameat2 unavailable")

    whitelist_api._renameat2_at = unavailable_renameat2
    try:
        raises(
            OSError,
            whitelist_api._atomic_private_bytes,
            sidecar.with_name("absent-sidecar.json"),
            raw,
            expected_current_exists=False,
            expected_current_sha256=None,
        )
        raises(
            OSError,
            whitelist_api._atomic_private_bytes,
            sidecar,
            raw,
            expected_current_exists=True,
            expected_current_sha256=whitelist_api._raw_sha256(raw_after),
        )
    finally:
        whitelist_api._renameat2_at = original_renameat2_at
    assert sidecar.read_bytes() == raw_after
    assert not sidecar.with_name("absent-sidecar.json").exists()


# Read-only discovery: one template of every type is selected without UUID config.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fake = FakePanel()
    targets = discover_templates(
        {"url": "http://127.0.0.1:3000", "token": "fake"},
        api_call_fn=fake,
    )
    assert tuple(targets) == FORMATS
    assert {item.format for item in targets.values()} == set(FORMATS)
    assert len({item.uuid for item in targets.values()}) == 5
    assert all(item.template_type for item in targets.values())
    assert len([item for item in fake.calls if item[0] == "PATCH"]) == 0

# Multiple templates of one type are ambiguous unless an exact name is selected.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fake = FakePanel()
    original = fake.listing[0]
    duplicate_uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "second-xray-template"))
    fake.templates[duplicate_uuid] = {
        **copy.deepcopy(fake.templates[original["uuid"]]),
        "uuid": duplicate_uuid,
        "name": "Second Xray Template",
    }
    fake.listing.append({
        "uuid": duplicate_uuid,
        "name": "Second Xray Template",
        "templateType": "XRAY_JSON",
        "viewPosition": 99,
    })
    panel = {"url": "http://127.0.0.1:3000", "token": "fake"}
    try:
        discover_templates(panel, api_call_fn=fake)
    except WhitelistAPIError as exc:
        assert "Test Xray Template" in str(exc)
        assert "Second Xray Template" in str(exc)
        assert "list-templates" in str(exc)
    else:
        raise AssertionError("ambiguous Xray templates were accepted without a selector")

    state = setup_state(root)
    inventory = list_template_candidates(state_file=state, api_call_fn=fake)
    xray_candidates = [item for item in inventory["templates"] if item["format"] == "xray"]
    assert {item["name"] for item in xray_candidates} == {
        "Test Xray Template", "Second Xray Template"
    }
    interactive_selector_path = root / "state" / "routing" / "template-selectors-interactive.json"
    selector_result = configure_template_selectors_interactive(
        state_file=state,
        selectors_file=interactive_selector_path,
        api_call_fn=fake,
        input_fn=lambda _prompt: "2",
        print_fn=lambda _line: None,
    )
    assert selector_result["selected_templates"]["xray"] == "Second Xray Template"
    assert stat.S_IMODE(interactive_selector_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(interactive_selector_path.parent.stat().st_mode) == 0o700
    assert load_template_selectors(interactive_selector_path)["xray"] == "Second Xray Template"

    selectors_path = _make_selector_file(root, {"xray": "Second Xray Template"})
    selected = discover_templates(
        panel,
        selectors=load_template_selectors(selectors_path),
        api_call_fn=fake,
    )
    assert selected["xray"].uuid == duplicate_uuid
    assert selected["xray"].name == "Second Xray Template"

# A mismatch between Panel's declared inventory total and returned rows is rejected.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state = setup_state(root)

    class IncompleteInventoryPanel(FakePanel):
        def __call__(self, panel, method, path, body=None):
            response = super().__call__(panel, method, path, body)
            if method == "GET" and path == TEMPLATE_LIST_PATH:
                response["total"] += 1
            return response

    raises(
        WhitelistAPIError,
        list_template_candidates,
        state_file=state,
        api_call_fn=IncompleteInventoryPanel(),
    )

# Preview uses the verified artifact and all five templates, but never PATCHes
# or creates backup/sidecar state.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    backup_dir = root / "state" / "routing" / "backups"
    result = preview_client_whitelist(
        expanded,
        state_file=state,
        sidecar_file=sidecar,
        api_call_fn=fake,
    )
    assert result["total_templates"] == 5
    assert result["changed_templates"] == 5
    selector_file = root / "state" / "routing" / "template-selectors.json"
    inspected = inspect_xray_template(state_file=state, selectors_file=selector_file, api_call_fn=fake)
    assert inspected["template"]["name"] == "Test Xray Template"
    assert inspected["proxy_candidates"] == [{"tag": "custom-vless-out", "protocol": "vless"}]
    assert inspected["panel_changed"] is False
    assert inspected["mode"] == "READ_ONLY_CLIENT_SUBSCRIPTION_TEMPLATE"
    assert inspected["role"] == "CLIENT_SUBSCRIPTION_TEMPLATE"
    assert inspected["required_outbounds"]["direct"]["present"] is False
    assert inspected["required_outbounds"]["direct"]["valid"] is False
    assert inspected["required_outbounds"]["block"]["present"] is False
    assert inspected["required_outbounds"]["block"]["valid"] is False
    assert inspected["proxy_resolution"] == {
        "status": "SINGLE_STATIC_CANDIDATE",
        "tag": "custom-vless-out",
    }
    assert load_xray_proxy_tag(selector_file) is None
    private_file(selector_file, {
        "schema_version": 1,
        "templates": {fmt: None for fmt in FORMATS},
        "xray_proxy_tag": "custom-vless-out",
    })
    assert load_xray_proxy_tag(selector_file) == "custom-vless-out"
    # The stock Remnawave template has only direct/block. A root-level
    # addVirtualHostAsOutbound directive makes the proxy appear dynamically
    # when Panel builds an actual user subscription.
    xray_uuid = next(uuid for uuid, item in fake.templates.items() if item["templateType"] == "XRAY_JSON")
    fake.templates[xray_uuid]["templateJson"] = {
        "routing": {"rules": []},
        "outbounds": [
            {"tag": "direct", "protocol": "freedom"},
            {"tag": "block", "protocol": "blackhole"},
        ],
        "remnawave": {"addVirtualHostAsOutbound": True},
    }
    host_state = setup_host_inspector_state(root)
    private_file(selector_file, {
        "schema_version": 1,
        "templates": {fmt: None for fmt in FORMATS},
        "xray_proxy_tag": "proxy",
    })
    fake.templates[xray_uuid]["templateJson"]["remnawave"] = {
        "injectHosts": [{
            "selector": {"type": "uuids", "values": ["another-host"]},
            "tagPrefix": "proxy",
        }]
    }
    inject_only_info = inspect_xray_template(
        state_file=state, host_state_file=host_state,
        selectors_file=selector_file, api_call_fn=fake,
    )
    assert inject_only_info["dynamic_proxy_panel_ready"] is False
    assert inject_only_info["host_binding_check"]["status"] == "NOT_CHECKED"
    raises(
        WhitelistAPIError,
        preview_client_whitelist,
        expanded,
        state_file=state,
        host_state_file=host_state,
        selectors_file=selector_file,
        api_call_fn=fake,
    )
    fake.templates[xray_uuid]["templateJson"]["remnawave"] = {
        "addVirtualHostAsOutbound": True
    }
    unbound_info = inspect_xray_template(
        state_file=state, host_state_file=host_state,
        selectors_file=selector_file, api_call_fn=fake,
    )
    assert unbound_info["proxy_resolution"]["status"] == "DYNAMIC_HOST_NOT_VERIFIED"
    assert unbound_info["dynamic_proxy_panel_ready"] is False
    raises(
        WhitelistAPIError,
        preview_client_whitelist,
        expanded,
        state_file=state,
        host_state_file=host_state,
        selectors_file=selector_file,
        api_call_fn=fake,
    )
    host_record = {
        "remark": "Primary Host",
        "xrayJsonTemplateUuid": xray_uuid,
        "isDisabled": False,
        "isHidden": False,
        "nodes": [],
        "inbound": {
            "configProfileUuid": "profile-1",
            "configProfileInboundUuid": "inbound-1",
        },
        "excludeFromSubscriptionTypes": [],
    }
    fake.hosts = [{key: value for key, value in host_record.items() if key != "excludeFromSubscriptionTypes"}]
    unknown_exclusions = inspect_xray_template_host_binding(
        xray_uuid, state_file=host_state, api_call_fn=fake,
    )
    assert unknown_exclusions["status"] == "FAIL"
    assert "subscription_exclusions_unknown" in unknown_exclusions["hosts"][0]["reasons"]

    fake.hosts = [{**host_record, "excludeFromSubscriptionTypes": ["XRAY_JSON"]}]
    excluded_host = inspect_xray_template_host_binding(
        xray_uuid, state_file=host_state, api_call_fn=fake,
    )
    assert excluded_host["status"] == "FAIL"
    assert "excluded_from_xray_json" in excluded_host["hosts"][0]["reasons"]

    fake.hosts = [host_record]
    private_file(selector_file, {
        "schema_version": 1,
        "templates": {fmt: None for fmt in FORMATS},
        "xray_proxy_tag": None,
    })
    dynamic_info = inspect_xray_template(
        state_file=state, host_state_file=host_state,
        selectors_file=selector_file, api_call_fn=fake,
    )
    assert dynamic_info["host_binding_check"]["status"] == "PANEL_READY"
    assert dynamic_info["host_binding_check"]["eligible_host_count"] == 1
    assert dynamic_info["host_binding_check"]["hosts"][0]["linked_node_count"] == 0
    assert dynamic_info["host_binding_check"]["hosts"][0]["nodes_linkage"] == "VISUAL_ONLY"
    assert dynamic_info["host_binding_check"]["user_squad_access"] == "NOT_VERIFIED"
    assert dynamic_info["dynamic_proxy_verification"] == {
        "panel_host_binding": "PANEL_READY",
        "user_squad_access": "NOT_VERIFIED",
        "generated_subscription_proxy": "NOT_VERIFIED",
    }
    assert dynamic_info["dynamic_proxy_panel_ready"] is True
    assert dynamic_info["remnawave_directives"]["addVirtualHostAsOutbound"] is True
    assert dynamic_info["mode"] == "READ_ONLY_CLIENT_SUBSCRIPTION_TEMPLATE"
    # The inspection result is operator-facing and must never serialize the
    # shared API credential or any authorization header.
    serialized_inspection = json.dumps(dynamic_info, ensure_ascii=False)
    assert "test-token-not-a-real-secret" not in serialized_inspection
    assert "Authorization" not in serialized_inspection
    assert "token" not in dynamic_info
    assert dynamic_info["required_outbounds"]["direct"]["valid"] is True
    assert dynamic_info["required_outbounds"]["block"]["valid"] is True
    assert dynamic_info["proxy_resolution"] == {
        "status": "REMNAWAVE_DYNAMIC_OUTBOUND_PANEL_READY",
        "tag": "proxy",
    }
    # A dynamic proxy and a static outbound with the same tag would create
    # duplicate proxy tags in the generated client configuration.
    fake.templates[xray_uuid]["templateJson"]["outbounds"].append({
        "tag": "proxy", "protocol": "vless",
    })
    collision_info = inspect_xray_template(
        state_file=state, host_state_file=host_state,
        selectors_file=selector_file, api_call_fn=fake,
    )
    assert collision_info["proxy_tag_collision"] is True
    assert collision_info["proxy_resolution"]["status"] == "DUPLICATE_PROXY_TAG_RISK"
    raises(
        WhitelistAPIError,
        preview_client_whitelist,
        expanded,
        state_file=state,
        host_state_file=host_state,
        selectors_file=selector_file,
        api_call_fn=fake,
    )
    fake.templates[xray_uuid]["templateJson"]["outbounds"].pop()

    dynamic_preview = preview_client_whitelist(
        expanded,
        state_file=state,
        host_state_file=host_state,
        sidecar_file=sidecar,
        selectors_file=selector_file,
        api_call_fn=fake,
    )
    assert dynamic_preview["changed_templates"] == 5
    xray_template = fake.templates[xray_uuid]["templateJson"]
    target = DiscoveredTemplate(
        "xray", xray_uuid, fake.templates[xray_uuid]["name"], "XRAY_JSON"
    )
    rendered_payload, _ = _render_payload(
        target,
        fake.templates[xray_uuid],
        load_test_expansion(expanded, root),
        {"schema_version": 1, "templates": {}},
    )
    rendered_xray = rendered_payload["templateJson"]
    generated_rules = [
        rule for rule in rendered_xray["routing"]["rules"]
        if str(rule.get("ruleTag", "")).startswith("server-deployment:client-whitelist:")
    ]
    assert generated_rules and all(rule["outboundTag"] == "proxy" for rule in generated_rules)
    assert [item["tag"] for item in rendered_xray["outbounds"]] == ["direct", "block"]
    assert rendered_xray["remnawave"]["addVirtualHostAsOutbound"] is True

    assert len([item for item in fake.calls if item[0] == "PATCH"]) == 0
    assert not sidecar.exists()
    assert not backup_dir.exists()

# Apply snapshots all templates, patches one by one, reads each back, and
# commits sing-box ownership state only after the five updates all succeed.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    backups = root / "state" / "routing" / "backups"
    original = copy.deepcopy(fake.templates)
    result = apply_client_whitelist(
        expanded,
        confirmed=True,
        state_file=state,
    selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
        sidecar_file=sidecar,
        backup_dir=backups,
        api_call_fn=fake,
    )
    assert result["applied"] is True
    assert result["changed_templates"] == 5
    xray_item = next(item for item in fake.templates.values() if item["templateType"] == "XRAY_JSON")
    generated_xray_rules = [rule for rule in xray_item["templateJson"]["routing"]["rules"] if str(rule.get("ruleTag", "")).startswith("server-deployment:client-whitelist:")]
    assert generated_xray_rules
    assert all(rule["outboundTag"] == "custom-vless-out" for rule in generated_xray_rules)
    backup = Path(result["backup"])
    assert backup.is_file()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert len(saved["templates"]) == 5
    assert all(item["payload"] for item in saved["templates"])
    assert sidecar.is_file()
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    assert "test-token-not-a-real-secret" not in backup.read_text(encoding="utf-8")
    assert any(call[0] == "PATCH" for call in fake.calls)
    # A second apply uses exact sing-box sidecar ownership and is idempotent.
    before_second = len([call for call in fake.calls if call[0] == "PATCH"])
    second = apply_client_whitelist(
        expanded,
        confirmed=True,
        state_file=state,
    selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
        sidecar_file=sidecar,
        backup_dir=backups,
        api_call_fn=fake,
    )
    after_second = len([call for call in fake.calls if call[0] == "PATCH"])
    assert second["applied"] is False
    assert second["reason"] == "already_current"
    assert after_second == before_second

# Explicit confirmation is mandatory; decline never performs a Panel write.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    raises(
        WhitelistAPIError,
        apply_client_whitelist,
        expanded,
        confirmed=False,
        state_file=state,
        api_call_fn=fake,
    )
    assert not any(call[0] == "PATCH" for call in fake.calls)

# Client Whitelist compensation is fail-closed when Panel read-back is
# unavailable after an ambiguous PATCH. A blind before-image PATCH could
# overwrite an operator change that happened after the forward commit.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fake = FakePanel()
    target_row = fake.listing[0]
    template_uuid = target_row["uuid"]
    before_payload = {
        "templateJson": {"routing": {"rules": [{"ruleTag": "original"}]}}
    }
    after_payload = {
        "templateJson": {"routing": {"rules": [{"ruleTag": "managed-after-image"}]}}
    }
    fake.templates[template_uuid]["templateJson"] = copy.deepcopy(after_payload["templateJson"])
    fake.rollback_get_fail_uuid = template_uuid
    operation = TemplateOperation(
        target=DiscoveredTemplate(
            format="xray",
            uuid=template_uuid,
            name=target_row["name"],
            template_type="XRAY_JSON",
        ),
        field="templateJson",
        before_payload=before_payload,
        after_payload=after_payload,
        before_sha256="0" * 64,
        after_sha256="1" * 64,
    )
    errors = _rollback(
        {"url": "http://127.0.0.1:3000", "token": "fake"},
        [operation],
        api_call_fn=fake,
    )
    assert len(errors) == 1 and "refusing a compensating PATCH" in errors[0], errors
    assert fake.rollback_get_fail_used
    assert fake.templates[template_uuid]["templateJson"] == after_payload["templateJson"]
    assert not any(call[0] == "PATCH" for call in fake.calls), fake.calls


# Even when GET succeeds, a third-party edit that no longer matches either
# the saved before-image or our exact after-image must never be overwritten.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    fake = FakePanel()
    target_row = fake.listing[0]
    template_uuid = target_row["uuid"]
    before_payload = {
        "templateJson": {"routing": {"rules": [{"ruleTag": "original"}]}}
    }
    after_payload = {
        "templateJson": {"routing": {"rules": [{"ruleTag": "managed-after-image"}]}}
    }
    operator_payload = {
        "routing": {"rules": [{"ruleTag": "operator-added-concurrently"}]}
    }
    fake.templates[template_uuid]["templateJson"] = copy.deepcopy(operator_payload)
    operation = TemplateOperation(
        target=DiscoveredTemplate(
            format="xray",
            uuid=template_uuid,
            name=target_row["name"],
            template_type="XRAY_JSON",
        ),
        field="templateJson",
        before_payload=before_payload,
        after_payload=after_payload,
        before_sha256="0" * 64,
        after_sha256="1" * 64,
    )
    errors = _rollback(
        {"url": "http://127.0.0.1:3000", "token": "fake"},
        [operation],
        api_call_fn=fake,
    )
    assert len(errors) == 1 and "does not match the operation after-image" in errors[0], errors
    assert fake.templates[template_uuid]["templateJson"] == operator_payload
    assert not any(call[0] == "PATCH" for call in fake.calls), fake.calls


# A timeout after the third Panel commit is treated as ambiguous. The failed
# operation and the previous two are restored in reverse order and read back.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    originals = copy.deepcopy(fake.templates)
    third_uuid = fake.listing[2]["uuid"]
    fake.fail_after_commit_uuid = third_uuid
    try:
        apply_client_whitelist(
            expanded,
            confirmed=True,
            state_file=state,
            selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
            sidecar_file=root / "state" / "routing" / "sidecar.json",
            backup_dir=root / "backups",
            api_call_fn=fake,
        )
    except WhitelistAPIError as exc:
        assert "all attempted templates were restored" in str(exc)
    else:
        raise AssertionError("ambiguous third PATCH failure was swallowed")
    assert fake.templates == originals
    patch_calls = [call for call in fake.calls if call[0] == "PATCH"]
    assert len(patch_calls) == 6  # three forward, three compensating patches
    assert [call[2]["uuid"] for call in patch_calls[3:]] == [
        fake.listing[2]["uuid"],
        fake.listing[1]["uuid"],
        fake.listing[0]["uuid"],
    ]

# An operator edit between preview and the first write blocks overwrite.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    first_uuid = fake.listing[0]["uuid"]
    fake.concurrent_change_uuid = first_uuid
    originals = copy.deepcopy(fake.templates)
    try:
        apply_client_whitelist(
            expanded,
            confirmed=True,
            state_file=state,
            selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
            backup_dir=root / "backups",
            sidecar_file=root / "sidecar.json",
            api_call_fn=fake,
        )
    except WhitelistAPIError as exc:
        assert "changed after preview" in str(exc)
    else:
        raise AssertionError("concurrent template change was overwritten")
    assert not any(call[0] == "PATCH" for call in fake.calls)

# Sidecar existence is part of the pre-image. A concurrent creation of an
# empty JSON sidecar (same parsed payload, different existence) must not be
# mistaken for the original absent sidecar or overwritten by publication.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    assert not sidecar.exists()
    external_bytes = b'{ "schema_version": 1, "templates": {} }\n'

    def create_equivalent_sidecar():
        sidecar.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        sidecar.write_bytes(external_bytes)
        sidecar.chmod(0o600)

    fake.sidecar_mutation_fn = create_equivalent_sidecar
    try:
        _api_apply_client_whitelist(
            expanded,
            confirmed=True,
            state_file=state,
            selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
            backup_dir=root / "backups",
            sidecar_file=sidecar,
            api_call_fn=fake,
        )
    except WhitelistAPIError as exc:
        assert "sidecar changed concurrently" in str(exc)
    else:
        raise AssertionError("concurrent sidecar creation was not detected")
    assert sidecar.read_bytes() == external_bytes
    assert all(
        fake.templates[item["uuid"]][
            "templateJson" if item["templateType"] in {"XRAY_JSON", "SINGBOX"} else "encodedTemplateYaml"
        ] == make_templates()[0][item["uuid"]][
            "templateJson" if item["templateType"] in {"XRAY_JSON", "SINGBOX"} else "encodedTemplateYaml"
        ]
        for item in fake.listing
    )


# An ambiguous local sidecar publication must not blindly restore its
# previous bytes over an operator edit made after the new sidecar was published.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    backup_dir = root / "backups"
    operator_bytes = b"operator sidecar edit after ambiguous publication\\n"
    original_atomic_write = whitelist_api._atomic_private_bytes
    injected = {"done": False}

    def publish_then_operator_edit(path, raw_bytes, **kwargs):
        result = original_atomic_write(path, raw_bytes, **kwargs)
        if Path(path) == sidecar and not injected["done"]:
            Path(path).write_bytes(operator_bytes)
            Path(path).chmod(0o600)
            injected["done"] = True
            raise OSError("simulated ambiguous failure after raw-byte sidecar publication")
        return result

    whitelist_api._atomic_private_bytes = publish_then_operator_edit
    try:
        try:
            apply_client_whitelist(
                expanded,
                confirmed=True,
                state_file=state,
                selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
                sidecar_file=sidecar,
                backup_dir=backup_dir,
                api_call_fn=fake,
            )
        except WhitelistAPIError as exc:
            # The public ActionPlan adapter reports an incomplete rollback:
            # exact raw-byte inventory classified the operator's invalid JSON
            # as UNKNOWN and refused to replace it with either transaction image.
            assert "rollback was incomplete" in str(exc), str(exc)
            assert "refusing compensation" in str(exc)
        else:
            raise AssertionError("ambiguous sidecar publication failure was swallowed")
        recovery_backups = list(backup_dir.glob("client-whitelist-*.json"))
        assert recovery_backups, "ambiguous sidecar publication did not preserve a recovery backup"
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in recovery_backups)
    finally:
        whitelist_api._atomic_private_bytes = original_atomic_write
    assert injected["done"]
    assert fake.templates == make_templates()[0]
    assert sidecar.read_bytes() == operator_bytes


# Incomplete compensating rollback is reported rather than hidden.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    state = setup_state(root)
    fake = FakePanel()
    fake.fail_after_commit_uuid = fake.listing[1]["uuid"]
    fake.rollback_fail_uuid = fake.listing[0]["uuid"]
    try:
        apply_client_whitelist(
            expanded,
            confirmed=True,
            state_file=state,
            selectors_file=_make_selector_file(root, {"xray": "Test Xray Template"}),
            backup_dir=root / "backups",
            sidecar_file=root / "sidecar.json",
            api_call_fn=fake,
        )
    except WhitelistAPIError as exc:
        assert "rollback was incomplete" in str(exc)
        assert "Recovery backup:" in str(exc)
    else:
        raise AssertionError("incomplete rollback was reported as successful")


# The lifecycle stores the exact baseline, performs idempotent updates, and
# restores the original template payloads and sidecar on disable.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    api_state = setup_state(root)
    fake = FakePanel()
    originals = copy.deepcopy(fake.templates)
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    backups = root / "state" / "routing" / "backups"
    initial_preview = preview_client_whitelist(
        expanded,
        formats=list(FORMATS),
        state_file=api_state,
        sidecar_file=sidecar,
        api_call_fn=fake,
    )

    enabled = enable_test_lifecycle(root,
        expanded,
        confirmed=True,
        expected_plan_fingerprint=initial_preview["plan_sha256"],
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        backup_dir=backups,
        template_api_call_fn=fake,
    )
    assert enabled["mode"] == "CLIENT_WHITELIST_ENABLED"
    assert enabled["status"] == "ACTIVE"
    assert enabled["formats"] == list(FORMATS)
    assert enabled["scope_mode"] == "ALL_FIVE_FORMATS_INSTALL_PROFILE"
    assert lifecycle.status(lifecycle_state)["status"] == "ACTIVE"
    assert lifecycle.status(lifecycle_state)["managed_template_count"] == 5
    assert lifecycle_state.exists()
    assert stat.S_IMODE(lifecycle_state.stat().st_mode) == 0o600
    assert stat.S_IMODE(lifecycle_state.parent.stat().st_mode) == 0o700
    assert fake.templates != originals
    assert sidecar.is_file()

    # Re-running with an unchanged artifact is idempotent and keeps the first baseline.
    patches_before_update = len([call for call in fake.calls if call[0] == "PATCH"])
    update_preview = preview_client_whitelist(
        expanded,
        formats=list(FORMATS),
        state_file=api_state,
        sidecar_file=sidecar,
        api_call_fn=fake,
    )
    updated = enable_test_lifecycle(root,
        expanded,
        confirmed=True,
        expected_plan_fingerprint=update_preview["plan_sha256"],
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        backup_dir=backups,
        template_api_call_fn=fake,
    )
    patches_after_update = len([call for call in fake.calls if call[0] == "PATCH"])
    assert updated["mode"] == "CLIENT_WHITELIST_UPDATED"
    assert updated["template_apply"]["applied"] is False
    assert patches_after_update == patches_before_update

    disable_preview = lifecycle.preview_disable(
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        template_api_call_fn=fake,
    )
    assert disable_preview["status"] == "READY"
    assert disable_preview["can_disable"] is True
    disabled = lifecycle.disable(
        confirmed=True,
        expected_state_sha256=disable_preview["state_sha256"],
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        backup_dir=backups,
        template_api_call_fn=fake,
    )
    assert disabled["status"] == "OFF"
    assert disabled["restored_formats"] == list(FORMATS)
    assert fake.templates == originals
    assert not sidecar.exists()
    assert lifecycle.status(lifecycle_state)["status"] == "OFF"
    assert Path(disabled["backup"]).is_file()

# A template change after the displayed preview invalidates the plan fingerprint.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    stale_preview = preview_client_whitelist(
        expanded,
        formats=list(FORMATS),
        state_file=api_state,
        sidecar_file=sidecar,
        api_call_fn=fake,
    )
    xray_uuid = fake.listing[0]["uuid"]
    fake.templates[xray_uuid]["templateJson"]["log"] = {"loglevel": "debug"}
    patches_before = len([call for call in fake.calls if call[0] == "PATCH"])
    try:
        enable_test_lifecycle(root,
            expanded,
            confirmed=True,
            expected_plan_fingerprint=stale_preview["plan_sha256"],
            client_whitelist_state_file=api_state,
            sidecar_file=sidecar,
            state_file=lifecycle_state,
            backup_dir=root / "backups",
            template_api_call_fn=fake,
        )
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "changed after preview" in str(exc)
    else:
        raise AssertionError("lifecycle accepted a stale template plan fingerprint")
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == patches_before
    assert not lifecycle_state.exists()

# Disable refuses to overwrite an operator's manual edit made after enable.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    manual_edit_preview = preview_client_whitelist(
        expanded,
        formats=list(FORMATS),
        state_file=api_state,
        sidecar_file=sidecar,
        api_call_fn=fake,
    )
    enable_test_lifecycle(root,
        expanded,
        confirmed=True,
        expected_plan_fingerprint=manual_edit_preview["plan_sha256"],
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        backup_dir=root / "backups",
        template_api_call_fn=fake,
    )
    xray_uuid = fake.listing[0]["uuid"]
    fake.templates[xray_uuid]["templateJson"]["log"] = {"loglevel": "debug"}
    patches_before = len([call for call in fake.calls if call[0] == "PATCH"])
    report = lifecycle.preview_disable(
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        template_api_call_fn=fake,
    )
    assert report["status"] == "CONFLICT"
    assert report["can_disable"] is False
    try:
        lifecycle.disable(
            confirmed=True,
            expected_state_sha256=report["state_sha256"],
            client_whitelist_state_file=api_state,
            sidecar_file=sidecar,
            state_file=lifecycle_state,
            backup_dir=root / "backups",
            template_api_call_fn=fake,
        )
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "manual changes" in str(exc)
    else:
        raise AssertionError("lifecycle disable overwrote a manual Panel template edit")
    patches_after = len([call for call in fake.calls if call[0] == "PATCH"])
    assert patches_after == patches_before
    assert lifecycle.status(lifecycle_state)["status"] == "ACTIVE"

# Disable compensation is also content-CAS: a concurrent Panel edit after
# an ambiguous restore PATCH must not be overwritten with the managed payload.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    preview = preview_client_whitelist(
        expanded, formats=list(FORMATS), state_file=api_state,
        sidecar_file=sidecar, api_call_fn=fake,
    )
    enable_test_lifecycle(
        root, expanded, confirmed=True,
        expected_plan_fingerprint=preview["plan_sha256"],
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, backup_dir=root / "backups",
        template_api_call_fn=fake,
    )
    xray_uuid = fake.listing[0]["uuid"]
    operator_payload = {"operator": "concurrent-edit-during-disable-rollback"}
    fake.fail_after_commit_uuid = xray_uuid
    fake.operator_change_after_commit_uuid = xray_uuid
    fake.operator_change_after_commit_payload = operator_payload
    disable_preview = lifecycle.preview_disable(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert disable_preview["status"] == "READY"
    patches_before = len([call for call in fake.calls if call[0] == "PATCH"])
    try:
        lifecycle.disable(
            confirmed=True,
            expected_state_sha256=disable_preview["state_sha256"],
            client_whitelist_state_file=api_state, sidecar_file=sidecar,
            state_file=lifecycle_state, backup_dir=root / "backups",
            template_api_call_fn=fake,
        )
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "rollback errors" in str(exc)
    else:
        raise AssertionError("disable swallowed an ambiguous PATCH with concurrent operator drift")
    patches_after = len([call for call in fake.calls if call[0] == "PATCH"])
    assert fake.operator_change_after_commit_used
    assert patches_after == patches_before + 1, (patches_before, patches_after)
    assert fake.templates[xray_uuid]["templateJson"] == operator_payload
    assert lifecycle.status(lifecycle_state)["status"] == "RECOVERY_REQUIRED"


# Sidecar compensation must preserve an operator-edited or unreadable file
# rather than unconditionally restoring the previous managed sidecar.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded = build_artifact(root)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    preview = preview_client_whitelist(
        expanded, formats=list(FORMATS), state_file=api_state,
        sidecar_file=sidecar, api_call_fn=fake,
    )
    enable_test_lifecycle(
        root, expanded, confirmed=True,
        expected_plan_fingerprint=preview["plan_sha256"],
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, backup_dir=root / "backups",
        template_api_call_fn=fake,
    )
    disable_preview = lifecycle.preview_disable(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert disable_preview["status"] == "READY"
    operator_sidecar_document = {
        "schema_version": 1,
        "templates": {
            fake.listing[0]["uuid"]: [{"tag": "operator-sidecar-edit-during-disable"}]
        },
    }
    operator_sidecar_bytes = (
        json.dumps(operator_sidecar_document, ensure_ascii=False, indent=2) + "\\n"
    ).encode("utf-8")
    original_restore_sidecar = lifecycle.whitelist_api._restore_sidecar_bytes
    injected = {"done": False}

    def restore_then_operator_edit(
        path, raw_bytes, *, existed_before,
        expected_current_exists, expected_current_sha256,
    ):
        original_restore_sidecar(
            path,
            raw_bytes,
            existed_before=existed_before,
            expected_current_exists=expected_current_exists,
            expected_current_sha256=expected_current_sha256,
        )
        if (
            not injected["done"]
            and not existed_before
            and raw_bytes is None
        ):
            Path(path).write_bytes(operator_sidecar_bytes)
            Path(path).chmod(0o600)
            injected["done"] = True

    lifecycle.whitelist_api._restore_sidecar_bytes = restore_then_operator_edit
    try:
        try:
            lifecycle.disable(
                confirmed=True,
                expected_state_sha256=disable_preview["state_sha256"],
                client_whitelist_state_file=api_state, sidecar_file=sidecar,
                state_file=lifecycle_state, backup_dir=root / "backups",
                template_api_call_fn=fake,
            )
        except lifecycle.ClientWhitelistLifecycleError as exc:
            assert "rollback errors" in str(exc)
        else:
            raise AssertionError("disable accepted a sidecar changed during compensation")
    finally:
        lifecycle.whitelist_api._restore_sidecar_bytes = original_restore_sidecar
    assert injected["done"]
    assert sidecar.read_bytes() == operator_sidecar_bytes
    assert lifecycle.status(lifecycle_state)["status"] == "RECOVERY_REQUIRED"


# Interactive apply confirmation follows the selected installer language.
_original_language = os.environ.get("SD_LANGUAGE")
try:
    os.environ["SD_LANGUAGE"] = "ru"
    assert _operator_text(
        "This will PATCH the five discovered Remnawave Subscription Templates.",
        "Будут изменены через PATCH пять обнаруженных Subscription Templates Remnawave.",
    ).startswith("Будут изменены")
    assert _operator_text("Type APPLY to continue: ", "Введи APPLY, чтобы продолжить: ") == "Введи APPLY, чтобы продолжить: "
    os.environ["SD_LANGUAGE"] = "en"
    assert _operator_text("Type APPLY to continue: ", "Введи APPLY, чтобы продолжить: ") == "Type APPLY to continue: "
finally:
    if _original_language is None:
        os.environ.pop("SD_LANGUAGE", None)
    else:
        os.environ["SD_LANGUAGE"] = _original_language

# Direct API helper CLI help follows the selected language and accepts ru_RU.
for locale, expected, forbidden in (
    ("ru", "Управление обнаружением шаблонов Remnawave", "Manage Remnawave Client Whitelist API"),
    ("ru_RU", "Управление обнаружением шаблонов Remnawave", "Manage Remnawave Client Whitelist API"),
    ("en", "Manage Remnawave Client Whitelist API", "Управление обнаружением шаблонов"),
):
    env = os.environ.copy()
    env["SD_LANGUAGE"] = locale
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "whitelist" / "api.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

# A non-TTY template selection must also surface a localized refusal.
env = os.environ.copy()
env["SD_LANGUAGE"] = "ru_RU"
selection = subprocess.run(
    [sys.executable, str(ROOT / "lib" / "routing" / "whitelist" / "api.py"), "select-templates"],
    text=True, capture_output=True, check=False, env=env,
)
assert selection.returncode != 0
assert "select-templates требует интерактивного терминала" in selection.stderr
assert "requires an interactive TTY" not in selection.stderr


# Local artifact/sidecar publication is one journaled resource. Inject a
# failure after the first replace and verify the exact original pair returns.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact_path = build_artifact(root)
    sidecar_path = Path(str(artifact_path) + ".manifest.json")
    original_artifact = artifact_path.read_bytes()
    original_sidecar = sidecar_path.read_bytes()
    expanded = load_test_expansion(artifact_path, root)
    replacement = ExpandedClientList(
        suffix_domains=expanded.suffix_domains + ("transaction-test.invalid",),
        exact_domains=expanded.exact_domains,
        networks=expanded.networks,
        source_metadata=copy.deepcopy(expanded.source_metadata),
    )
    replacement.source_metadata["expected_expansion"]["combined_suffix_domains"] = len(replacement.suffix_domains)
    replacement.source_metadata["expected_expansion"]["total_domains"] = len(replacement.suffix_domains) + len(replacement.exact_domains)
    original_replace = dlc_module.os.replace
    failed = {"done": False}
    def fail_second_publication(src, dst):
        if Path(dst) == sidecar_path and not failed["done"]:
            failed["done"] = True
            raise OSError("injected sidecar publication failure")
        return original_replace(src, dst)
    dlc_module.os.replace = fail_second_publication
    try:
        raises(dlc_module.DLCExpansionError, write_test_expansion, artifact_path, replacement, root)
    finally:
        dlc_module.os.replace = original_replace
    assert failed["done"]
    assert artifact_path.read_bytes() == original_artifact
    assert sidecar_path.read_bytes() == original_sidecar
    assert load_test_expansion(artifact_path, root)
    assert not dlc_module._tx_journal_path(artifact_path).exists()

# A missing rollback backup is never treated as success: the recovery journal
# remains visible and the operation fails closed for a later explicit retry.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact_path = build_artifact(root)
    sidecar_path = Path(str(artifact_path) + ".manifest.json")
    expanded = load_test_expansion(artifact_path, root)
    replacement = ExpandedClientList(
        suffix_domains=expanded.suffix_domains + ("recovery-test.invalid",),
        exact_domains=expanded.exact_domains,
        networks=expanded.networks,
        source_metadata=copy.deepcopy(expanded.source_metadata),
    )
    replacement.source_metadata["expected_expansion"]["combined_suffix_domains"] = len(replacement.suffix_domains)
    replacement.source_metadata["expected_expansion"]["total_domains"] = len(replacement.suffix_domains) + len(replacement.exact_domains)
    original_replace = dlc_module.os.replace
    original_restore = dlc_module._tx_restore
    seen = {"publication": False}
    def fail_publication_and_restore(src, dst):
        if Path(dst) == sidecar_path and not seen["publication"]:
            seen["publication"] = True
            raise OSError("injected sidecar publication failure")
        return original_replace(src, dst)
    def fail_restore(target, entry):
        raise OSError("injected rollback failure")
    dlc_module.os.replace = fail_publication_and_restore
    dlc_module._tx_restore = fail_restore
    try:
        raises(dlc_module.WhitelistArtifactRecoveryRequired, write_test_expansion, artifact_path, replacement, root)
    finally:
        dlc_module.os.replace = original_replace
        dlc_module._tx_restore = original_restore
    journal = dlc_module._tx_journal_path(artifact_path)
    assert journal.is_file()
    journal_doc = json.loads(journal.read_text(encoding="utf-8"))
    assert journal_doc["phase"] == "RECOVERY_REQUIRED"
    # Retry reconciliation with the original restore implementation.
    dlc_module.recover_expansion_transaction(artifact_path)
    assert load_test_expansion(artifact_path, root)
    assert not journal.exists()

# Repeated publication of identical expanded data is a semantic no-op for the
# artifact hash and remains readable; every run gets a fresh provenance time.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact_path = build_artifact(root)
    expanded = load_test_expansion(artifact_path, root)
    digest1 = write_test_expansion(artifact_path, expanded, root)
    digest2 = write_test_expansion(artifact_path, expanded, root)
    assert digest1 == digest2
    assert load_test_expansion(artifact_path, root)

# An immutable candidate publishes its exact preview bytes and uses content CAS
# under the artifact lock; a stale second apply cannot replace the first result.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact_path = build_artifact(root)
    sidecar_path = Path(str(artifact_path) + ".manifest.json")
    expanded = load_test_expansion(artifact_path, root)
    artifact_bytes, sidecar_bytes = dlc_module.render_expansion_candidate(
        expanded,
        generated_at="2026-12-17T00:00:00+00:00",
    )
    expected_before = {
        "artifact": dlc_module._tx_digest(artifact_path.read_bytes()),
        "sidecar": dlc_module._tx_digest(sidecar_path.read_bytes()),
    }
    candidate_digest = dlc_module.publish_expansion_candidate(
        artifact_path,
        artifact_bytes,
        sidecar_bytes,
        expected_before=expected_before,
        operation_id="f" * 32,
    )
    assert candidate_digest == hashlib.sha256(artifact_bytes).hexdigest()
    assert artifact_path.read_bytes() == artifact_bytes
    assert sidecar_path.read_bytes() == sidecar_bytes
    saved_artifact = artifact_path.read_bytes()
    saved_sidecar = sidecar_path.read_bytes()
    # The same immutable operation is safe to retry after an already verified
    # local commit, even though its original before-fingerprint is now stale.
    digest_retry = dlc_module.publish_expansion_candidate(
        artifact_path,
        artifact_bytes,
        sidecar_bytes,
        expected_before=expected_before,
        operation_id="f" * 32,
    )
    assert digest_retry == candidate_digest
    assert artifact_path.read_bytes() == saved_artifact
    assert sidecar_path.read_bytes() == saved_sidecar

    # A different candidate cannot reuse the stale before-fingerprint.
    changed_artifact = artifact_bytes + b"\n"
    changed_metadata = json.loads(sidecar_bytes.decode("utf-8"))
    changed_metadata["output_sha256"] = hashlib.sha256(changed_artifact).hexdigest()
    changed_sidecar = (
        json.dumps(changed_metadata, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")
    raises(
        dlc_module.DLCExpansionError,
        dlc_module.publish_expansion_candidate,
        artifact_path,
        changed_artifact,
        changed_sidecar,
        expected_before=expected_before,
        operation_id="e" * 32,
    )
    assert artifact_path.read_bytes() == saved_artifact
    assert sidecar_path.read_bytes() == saved_sidecar


# Crash-recovery regressions: construct a durable APPLYING journal, kill a
# real subprocess after the external Panel mutation, then recover in a fresh
# process against the same fake Panel and private lifecycle files.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    target_row = fake.listing[0]
    target = DiscoveredTemplate("xray", target_row["uuid"], target_row["name"], "XRAY_JSON")
    before = {"templateJson": copy.deepcopy(fake.templates[target.uuid]["templateJson"])}
    after = {"templateJson": {"routing": {"rules": [{"ruleTag": "crash-recovery-after"}]}}}
    previous = None
    record = {
        "format": "xray", "template_type": "XRAY_JSON", "name": target.name,
        "uuid": target.uuid, "field": "templateJson",
        "original_payload": before, "original_sha256": whitelist_api._sha256(before),
        "managed_payload": after, "managed_sha256": whitelist_api._sha256(after),
    }
    apply_backup = write_apply_recovery_backup(
        root, record, {"schema_version": 1, "templates": {}}
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY", previous,
        [lifecycle._journal_resource(record, before, after)],
        lifecycle._journal_sidecar({"schema_version": 1, "templates": {}}, False),
        {"schema_version": 1, "templates": {}}, False, backup=apply_backup,
        sidecar_file=sidecar,
    )
    applying = {
        "schema_version": lifecycle.STATE_SCHEMA, "kind": lifecycle.STATE_KIND,
        "status": "APPLYING", "created_at": lifecycle._now(), "updated_at": lifecycle._now(),
        "formats": ["xray"], "templates": [record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}}, "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}}, "managed_sidecar_existed": False,
        "transaction_journal": journal,
    }
    lifecycle._write_state(lifecycle_state, applying)

    # This legacy API test keeps a separate-process interruption smoke.
    # The disk-backed post-PATCH SIGKILL recovery contract is exercised in
    # tests/client-whitelist-crash-recovery.py.
    child = subprocess.Popen([sys.executable, "-c", "import os,signal; os.kill(os.getpid(),signal.SIGKILL)"])
    assert child.wait() == -signal.SIGKILL
    fake.templates[target.uuid]["templateJson"] = copy.deepcopy(after["templateJson"])

    # Recover exact AFTER to BEFORE and verify idempotence.
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert preview["status"] == "READY", preview
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=preview["transaction_id"],
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert result["status"] == "OFF", result
    assert fake.templates[target.uuid]["templateJson"] == before["templateJson"]
    second_preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert second_preview["status"] == "NOT_REQUIRED"

# A third-party Panel value blocks the entire transaction before any
# compensating PATCH is sent; the operator value and journal survive.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    target_row = fake.listing[0]
    target = DiscoveredTemplate("xray", target_row["uuid"], target_row["name"], "XRAY_JSON")
    before = {"templateJson": copy.deepcopy(fake.templates[target.uuid]["templateJson"])}
    after = {"templateJson": {"routing": {"rules": [{"ruleTag": "after"}]}}}
    record = {
        "format": "xray", "template_type": "XRAY_JSON", "name": target.name,
        "uuid": target.uuid, "field": "templateJson",
        "original_payload": before, "original_sha256": whitelist_api._sha256(before),
        "managed_payload": after, "managed_sha256": whitelist_api._sha256(after),
    }
    apply_backup = write_apply_recovery_backup(
        root, record, {"schema_version": 1, "templates": {}}
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY", None,
        [lifecycle._journal_resource(record, before, after)],
        lifecycle._journal_sidecar({"schema_version": 1, "templates": {}}, False),
        {"schema_version": 1, "templates": {}}, False, backup=apply_backup,
        sidecar_file=sidecar,
    )
    applying = {
        "schema_version": lifecycle.STATE_SCHEMA, "kind": lifecycle.STATE_KIND,
        "status": "APPLYING", "created_at": lifecycle._now(), "updated_at": lifecycle._now(),
        "formats": ["xray"], "templates": [record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}}, "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}}, "managed_sidecar_existed": False,
        "transaction_journal": journal,
    }
    lifecycle._write_state(lifecycle_state, applying)
    third_party = {"operator": "new-rule"}
    fake.templates[target.uuid]["templateJson"] = third_party
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"]
    before_patches = len([call for call in fake.calls if call[0] == "PATCH"])
    result = lifecycle.recover_interrupted_lifecycle(
        confirmed=True, expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert result["status"] == "RECOVERY_REQUIRED", result
    after_patches = len([call for call in fake.calls if call[0] == "PATCH"])
    assert after_patches == before_patches
    assert fake.templates[target.uuid]["templateJson"] == third_party
    retained = lifecycle._load_state(lifecycle_state)
    assert retained["transaction_journal"]["transaction_id"] == journal["transaction_id"]



# A disabled sidecar with an operator-created file is THIRD even when the
# parsed empty mapping equals the default; existence is part of its identity.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    target_row = fake.listing[0]
    target = DiscoveredTemplate("xray", target_row["uuid"], target_row["name"], "XRAY_JSON")
    before = {"templateJson": copy.deepcopy(fake.templates[target.uuid]["templateJson"])}
    after = {"templateJson": {"routing": {"rules": [{"ruleTag": "after-sidecar"}]}}}
    record = {
        "format": "xray", "template_type": "XRAY_JSON", "name": target.name,
        "uuid": target.uuid, "field": "templateJson",
        "original_payload": before, "original_sha256": whitelist_api._sha256(before),
        "managed_payload": after, "managed_sha256": whitelist_api._sha256(after),
    }
    apply_backup = write_apply_recovery_backup(
        root, record, {"schema_version": 1, "templates": {}}
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY", None,
        [lifecycle._journal_resource(record, before, after)],
        lifecycle._journal_sidecar({"schema_version": 1, "templates": {}}, False),
        {"schema_version": 1, "templates": {}}, False, backup=apply_backup,
        sidecar_file=sidecar,
    )
    applying = {
        "schema_version": lifecycle.STATE_SCHEMA, "kind": lifecycle.STATE_KIND,
        "status": "APPLYING", "created_at": lifecycle._now(), "updated_at": lifecycle._now(),
        "formats": ["xray"], "templates": [record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}}, "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}}, "managed_sidecar_existed": False,
        "transaction_journal": journal,
    }
    lifecycle._write_state(lifecycle_state, applying)
    fake.templates[target.uuid]["templateJson"] = copy.deepcopy(after["templateJson"])
    # Empty sidecar file differs from an absent sidecar: ownership/existence
    # cannot be normalized away by load_singbox_sidecar().
    sidecar.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    sidecar.write_text(json.dumps({"schema_version": 1, "templates": {}}), encoding="utf-8")
    sidecar.chmod(0o600)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert preview["status"] == "RECOVERY_REQUIRED"
    assert any(item["resource"] == "singbox-sidecar" and item["classification"] == "THIRD" for item in preview["resources"])

# A malformed journal must refuse recovery and must never PATCH Panel.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    api_state = setup_state(root)
    fake = FakePanel()
    sidecar = root / "state" / "routing" / "sidecar.json"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    target_row = fake.listing[0]
    target = DiscoveredTemplate("xray", target_row["uuid"], target_row["name"], "XRAY_JSON")
    before = {"templateJson": copy.deepcopy(fake.templates[target.uuid]["templateJson"])}
    after = {"templateJson": {"operator": "managed-after"}}
    record = {
        "format": "xray", "template_type": "XRAY_JSON", "name": target.name,
        "uuid": target.uuid, "field": "templateJson",
        "original_payload": before, "original_sha256": whitelist_api._sha256(before),
        "managed_payload": after, "managed_sha256": whitelist_api._sha256(after),
    }
    apply_backup = write_apply_recovery_backup(
        root, record, {"schema_version": 1, "templates": {}}
    )
    journal = lifecycle._build_transaction_journal(
        "APPLY", None, [lifecycle._journal_resource(record, before, after)],
        lifecycle._journal_sidecar({"schema_version": 1, "templates": {}}, False),
        {"schema_version": 1, "templates": {}}, False, backup=apply_backup,
        sidecar_file=sidecar,
    )
    journal["resources"][0]["before_sha256"] = "0" * 64
    applying = {
        "schema_version": lifecycle.STATE_SCHEMA, "kind": lifecycle.STATE_KIND,
        "status": "APPLYING", "created_at": lifecycle._now(), "updated_at": lifecycle._now(),
        "formats": ["xray"], "templates": [record],
        "baseline_sidecar": {"schema_version": 1, "templates": {}}, "baseline_sidecar_existed": False,
        "managed_sidecar": {"schema_version": 1, "templates": {}}, "managed_sidecar_existed": False,
        "transaction_journal": journal,
    }
    lifecycle._write_state(lifecycle_state, applying)
    preview = lifecycle.preview_recovery(
        client_whitelist_state_file=api_state, sidecar_file=sidecar,
        state_file=lifecycle_state, template_api_call_fn=fake,
    )
    assert preview["status"] == "RECOVERY_REQUIRED" and not preview["can_recover"]
    before_patches = len([call for call in fake.calls if call[0] == "PATCH"])
    recovery = lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=preview["state_sha256"],
        expected_transaction_id=journal["transaction_id"],
        client_whitelist_state_file=api_state,
        sidecar_file=sidecar,
        state_file=lifecycle_state,
        template_api_call_fn=fake,
    )
    assert recovery["status"] == "RECOVERY_REQUIRED"
    assert recovery["panel_changed"] is False
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == before_patches
    evidence_file = Path(recovery["evidence_file"])
    assert evidence_file.is_file()
    evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
    assert evidence["classification"] == "UNKNOWN"



# F-05 legacy Panel behavior model: two independent clients can read the same
# content and issue unconditional writes; the later write overwrites the first.
# MOCK ONLY: this demonstrates the race shape, not live Remnawave behavior.
with tempfile.TemporaryDirectory() as temporary:
    shared = {"template": {"revisionless": "initial"}}
    lock = threading.Lock()
    outcomes = []
    barrier = threading.Barrier(2)
    def read_shared():
        with lock:
            return copy.deepcopy(shared["template"])
    def patch_shared(payload):
        with lock:
            shared["template"] = copy.deepcopy(payload)
    def client(name, payload):
        observed = read_shared()
        barrier.wait()
        patch_shared(payload)
        outcomes.append((name, observed, read_shared()))
    a = threading.Thread(target=client, args=("A", {"writer": "A"}))
    b = threading.Thread(target=client, args=("B", {"writer": "B"}))
    a.start(); b.start(); a.join(); b.join()
    assert len(outcomes) == 2
    assert all(item[1] == {"revisionless": "initial"} for item in outcomes)
    assert shared["template"] in ({"writer": "A"}, {"writer": "B"})
print("F-05 legacy Panel mock demonstrates last-write-wins between independent clients (MOCK ONLY).")


# F-05 independent-process race model: both clients observe V1 before either
# unconditional PATCH; exactly one final writer survives in the revisionless mock.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    data_file = root / "panel-template.json"
    data_file.write_text(json.dumps({"value": "V1"}), encoding="utf-8")
    child_code = r"""
import json, sys, time
from pathlib import Path
data = Path(sys.argv[1]); gate = Path(sys.argv[2]); name = sys.argv[3]
observed = json.loads(data.read_text())
staged = gate / (name + ".tmp")
staged.write_text(json.dumps(observed))
staged.replace(gate / (name + ".read"))  # the parent polls for a complete file
while not (gate / "go").exists():
    time.sleep(0.01)
data.write_text(json.dumps({"writer": name, "based_on": observed["value"]}))
"""
    procs = [subprocess.Popen([sys.executable, "-c", child_code, str(data_file), str(root), name]) for name in ("A", "B")]
    deadline = time.monotonic() + 10
    while not all((root / (name + ".read")).is_file() for name in ("A", "B")):
        if time.monotonic() > deadline:
            raise AssertionError("independent clients did not both read V1")
        time.sleep(0.01)
    assert json.loads((root / "A.read").read_text()) == {"value": "V1"}
    assert json.loads((root / "B.read").read_text()) == {"value": "V1"}
    (root / "go").write_text("go", encoding="ascii")
    assert [proc.wait(timeout=10) for proc in procs] == [0, 0]
    final = json.loads(data_file.read_text())
    assert final["writer"] in {"A", "B"} and final["based_on"] == "V1"
print("F-05 two-process last-write-wins race reproduced with independent Panel clients (MOCK ONLY).")

print("Client Whitelist API discovery, preview, apply, rollback and lifecycle tests passed.")
