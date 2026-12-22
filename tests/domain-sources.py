#!/usr/bin/env python3
"""Regression tests for operator-managed Client Whitelist domain sources."""
from __future__ import annotations

import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.domain_sources import (  # noqa: E402
    DomainSourceError,
    apply_source_document,
    load_source_override,
    parse_domain_source_document_text,
    validate_domain_source_document,
    write_source_override,
)
from routing.whitelist import dlc  # noqa: E402
from routing import domain_sources as domain_sources_module  # noqa: E402
from management.action_contracts import ActionPlan, ActionStatus, PlanTarget  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "protection_manager", ROOT / "lib" / "routing" / "protection_manager.py"
)
pm = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pm
spec.loader.exec_module(pm)


# The public source override writer is limited to custom/staged paths.
active_override_document = {
    "schema_version": 1,
    "dlc": {"tags": ["youtube"]},
    "client_whitelist": {"extra_domains": [], "extra_cidrs": []},
}
try:
    write_source_override(
        active_override_document,
        path=domain_sources_module.DEFAULT_OVERRIDE_FILE,
    )
except DomainSourceError as exc:
    assert "save_domain_source_overrides" in str(exc)
else:
    raise AssertionError("direct active source override write was not blocked")


# The active editor writer must use the same private single-inode lock contract
# as ordered_lock_lease and provider selection. Unsafe pre-existing lock files
# are rejected without chmod/chown repair or override publication.
lock_test_document = {
    **active_override_document,
    "client_whitelist": {
        "extra_domains": ["domain:lock-test.example"],
        "extra_cidrs": ["198.51.100.0/24"],
    },
}
for lock_case in ("mode", "hardlink", "owner"):
    if lock_case == "owner" and os.geteuid() != 0:
        continue
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        state_dir = root / "state" / "routing" / "sources"
        state_dir.mkdir(parents=True)
        os.chmod(state_dir, 0o700)
        override_path = state_dir / "client-whitelist-overrides.yaml"
        lock_path = state_dir / ".client-whitelist-overrides.lock"
        lock_path.write_bytes(b"lock fixture")
        os.chmod(lock_path, 0o640 if lock_case == "mode" else 0o600)
        alias_path = state_dir / "lock-alias"
        if lock_case == "hardlink":
            os.link(lock_path, alias_path)
        elif lock_case == "owner":
            os.chown(lock_path, 65534, -1)

        fake_data = root / "dlc" / "data"
        fake_data.mkdir(parents=True)
        opened_flags = []
        real_open = os.open

        def capture_lock_open(path_arg, flags, mode=0o777, *, dir_fd=None):
            if Path(path_arg) == lock_path:
                opened_flags.append(flags)
            if dir_fd is None:
                return real_open(path_arg, flags, mode)
            return real_open(path_arg, flags, mode, dir_fd=dir_fd)

        with patch.object(pm, "verify_dlc_checkout", return_value=fake_data):
            with patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
                with patch.object(pm.os, "open", side_effect=capture_lock_open):
                    try:
                        pm.save_domain_source_overrides(
                            lock_test_document,
                            confirmed=True,
                            override_file=override_path,
                            backup_dir=root / "backups",
                        )
                    except pm.ProtectionManagerError as exc:
                        message = str(exc).lower()
                        assert ("lock" in message) or ("блокиров" in message)
                    else:
                        raise AssertionError(f"unsafe {lock_case} lock file was accepted")

        lock_info = lock_path.stat()
        assert opened_flags and (opened_flags[0] & getattr(os, "O_CLOEXEC", 0))
        assert not override_path.exists()
        assert stat.S_IMODE(lock_info.st_mode) == (0o640 if lock_case == "mode" else 0o600)
        if lock_case == "hardlink":
            assert lock_info.st_nlink == 2
            assert alias_path.stat().st_ino == lock_info.st_ino
        elif lock_case == "owner":
            assert lock_info.st_uid == 65534


# Stale-artifact errors use localized templates and a menu path supplied by the
# installer. Renaming a menu item only requires changing its locale entry.
_rebuild_menu_path = (
    "Управление сервером → Маршрутизация и защита → Источники доменов и Whitelist "
    "→ Обновить Whitelist и синхронизировать шаблоны"
)
with patch.dict(os.environ, {
    "SD_CLIENT_WHITELIST_REBUILD_MENU_PATH": _rebuild_menu_path,
    "SD_CLIENT_WHITELIST_STALE_DLC_TAGS_TEMPLATE": (
        "DLC-теги устарели. Пересоберите через меню: {path}"
    ),
    "SD_CLIENT_WHITELIST_STALE_RENDERER_TAGS_TEMPLATE": (
        "Теги маршрутизации устарели. Пересоберите через меню: {path}"
    ),
}):
    assert dlc._stale_generated_whitelist_message("dlc_tags_sha256") == (
        "DLC-теги устарели. Пересоберите через меню: " + _rebuild_menu_path
    )
    assert dlc._stale_generated_whitelist_message("renderer_tags") == (
        "Теги маршрутизации устарели. Пересоберите через меню: " + _rebuild_menu_path
    )

with patch.dict(os.environ, {"SD_LANGUAGE": "ru"}, clear=True):
    assert "Пересоберите локальный список командой client-build." in (
        dlc._stale_generated_whitelist_message("dlc_tags_sha256")
    )


def write_ru_zone(path: Path, count: int = 1100) -> None:
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, count + 1)
    ]
    path.write_text("# test RU-zone fixture\n" + "\n".join(rows) + "\n", encoding="utf-8")


BASE = dlc.load_source_manifest(overrides_path=None)
BASE_DOCUMENT = {
    "schema_version": 1,
    "dlc": {"tags": list(BASE["dlc"]["tags"])},
    "client_whitelist": {
        "extra_domains": list(BASE["client_whitelist"]["extra_domains"]),
        "extra_cidrs": list(BASE["client_whitelist"]["extra_cidrs"]),
    },
}

# Validates the exact schema and rejects unsafe tags, invalid domains, CIDRs,
# duplicates, unknown keys and duplicate YAML mapping keys.
valid_document = validate_domain_source_document(BASE_DOCUMENT)
assert "tiktok" in valid_document["dlc"]["tags"]
assert len(valid_document["client_whitelist"]["extra_domains"]) == 99
assert len(valid_document["client_whitelist"]["extra_cidrs"]) == 18

bad = dict(BASE_DOCUMENT)
bad["dlc"] = {"tags": ["../outside"]}
try:
    validate_domain_source_document(bad)
except DomainSourceError:
    pass
else:
    raise AssertionError("path traversal DLC tag was accepted")

bad = {
    "schema_version": 1,
    "dlc": {"tags": ["youtube"]},
    "client_whitelist": {
        "extra_domains": ["https://example.com/path"],
        "extra_cidrs": ["198.51.100.0/24"],
    },
}
try:
    validate_domain_source_document(bad)
except DomainSourceError:
    pass
else:
    raise AssertionError("URL was accepted as a domain source")

bad["client_whitelist"]["extra_domains"] = ["example.com"]
bad["client_whitelist"]["extra_cidrs"] = ["2001:db8::/32"]
try:
    validate_domain_source_document(bad)
except DomainSourceError:
    pass
else:
    raise AssertionError("IPv6 CIDR was accepted into the IPv4 source list")

try:
    parse_domain_source_document_text(
        "schema_version: 1\nschema_version: 1\ndlc: {tags: [youtube]}\n"
        "client_whitelist: {extra_domains: [], extra_cidrs: [198.51.100.0/24]}\n"
    )
except DomainSourceError:
    pass
else:
    raise AssertionError("duplicate YAML keys were accepted")


# Source override files are private and produce an immutable manifest overlay.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    override = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube", "google"]},
        "client_whitelist": {
            "extra_domains": ["domain:custom.example", "full:login.other.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    digest = write_source_override(override, path=override_path)
    loaded, loaded_digest = load_source_override(override_path)
    assert loaded == override
    assert loaded_digest == digest
    assert hashlib.sha256(override_path.read_bytes()).hexdigest() == digest
    assert stat.S_IMODE(override_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(override_path.parent.stat().st_mode) == 0o700

    effective = dlc.load_source_manifest(overrides_path=override_path)
    assert effective["dlc"]["tags"] == ["youtube", "google"]
    assert effective["client_whitelist"]["extra_domains"] == [
        "domain:custom.example", "full:login.other.example"
    ]
    assert "target_counts" not in effective["guide"]
    assert effective["_source_overrides_sha256"] == digest
    assert BASE["dlc"]["tags"] != effective["dlc"]["tags"]
    assert BASE["client_whitelist"]["extra_domains"] != effective["client_whitelist"]["extra_domains"]


# A symlinked override is rejected, and the loader uses O_NOFOLLOW plus
# fstat on the descriptor it actually parses rather than stat/read_bytes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    real_file = root / "real.yaml"
    link_file = root / "client-whitelist-overrides.yaml"
    real_file.write_text(
        "schema_version: 1\\ndlc: {tags: [youtube]}\\n"
        "client_whitelist: {extra_domains: [], extra_cidrs: [198.51.100.0/24]}\\n",
        encoding="utf-8",
    )
    real_file.chmod(0o600)
    link_file.symlink_to(real_file)
    try:
        load_source_override(link_file)
    except DomainSourceError:
        pass
    else:
        raise AssertionError("symlinked source override was accepted")


# Runtime overrides allow the operator to alter tags/domain counts while
# retaining the pinned DLC commit, dynamic output counts, RU-zone overlap
# validation, and SHA-bound generated-artifact provenance.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "sources" / "overrides.yaml"
    doc = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:custom.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    write_source_override(doc, path=override_path)
    manifest = dlc.load_source_manifest(overrides_path=override_path)
    assert manifest["_source_manifest_sha256"] == hashlib.sha256(
        Path(manifest["_source_manifest_path"]).read_bytes()
    ).hexdigest()
    assert manifest["_source_override_raw_sha256"] == hashlib.sha256(
        override_path.read_bytes()
    ).hexdigest()
    assert manifest["_source_override_path"] == str(override_path.absolute())

    data = root / "dlc" / "data"
    data.mkdir(parents=True)
    (data / "youtube").write_text(
        "include:google\ndomain:youtube.fixture.invalid\nfull:login.youtube.example\n",
        encoding="utf-8",
    )
    (data / "google").write_text("domain:google.fixture.invalid\n", encoding="utf-8")
    ru_zone = root / "ru.zone"
    write_ru_zone(ru_zone, 1100)

    observed_tags = {}
    expanded = dlc.expand_client_whitelist(
        manifest,
        data,
        ru_zone_path=ru_zone,
        pinned_checkout_verified=True,
        observed_dlc_files=observed_tags,
    )
    assert set(observed_tags) == {"youtube", "google"}
    for tag in ("youtube", "google"):
        observed = observed_tags[tag]
        source_path = data / tag
        assert observed["path"] == str(source_path)
        assert observed["sha256"] == hashlib.sha256(source_path.read_bytes()).hexdigest()
        assert observed["size_bytes"] == source_path.stat().st_size
    assert expanded.source_metadata["dlc_tag_files"] == {
        tag: observed_tags[tag] for tag in ("google", "youtube")
    }
    assert expanded.suffix_domains == (
        "custom.example", "google.fixture.invalid", "youtube.fixture.invalid"
    )
    assert expanded.exact_domains == ("login.youtube.example",)
    assert expanded.networks == ("198.51.100.0/24",)
    assert expanded.source_metadata["source_overrides_sha256"] == manifest["_source_overrides_sha256"]
    assert expanded.source_metadata["expected_expansion"] == {
        "dlc_suffix_domains": 2,
        "combined_suffix_domains": 3,
        "exact_domains": 1,
        "total_domains": 4,
        "cidrs": 1,
    }

    output = root / "state" / "generated" / "client-whitelist.txt"
    generated_sha = dlc.write_expansion(
        output, expanded, overrides_path=override_path
    )
    loaded_expansion = dlc.load_generated_expansion(
        output, overrides_path=override_path
    )
    assert loaded_expansion.suffix_domains == expanded.suffix_domains
    assert loaded_expansion.exact_domains == expanded.exact_domains
    assert loaded_expansion.networks == expanded.networks
    assert hashlib.sha256(output.read_bytes()).hexdigest() == generated_sha

    changed = {
        **doc,
        "client_whitelist": {
            "extra_domains": ["domain:changed.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    write_source_override(changed, path=override_path)
    try:
        dlc.load_generated_expansion(output, overrides_path=override_path)
    except dlc.DLCExpansionError as exc:
        assert "source overrides are stale" in str(exc)
    else:
        raise AssertionError("old generated artifact survived a domain source edit")


# The user-facing save transaction verifies the exact pinned repository and
# tag files, makes a private backup before replacement, and invalid input
# cannot alter a previously saved override.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    first = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:first.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        saved = pm.save_domain_source_overrides(
            first,
            confirmed=True,
            override_file=override_path,
            backup_dir=backup_dir,
        )
    assert saved["mode"] == "DOMAIN_SOURCE_OVERRIDES_SAVED"
    assert saved["panel_changed"] is False and saved["firewall_changed"] is False
    assert saved["generated_artifact_must_be_rebuilt"] is True
    assert saved["backup"] is None
    original_bytes = override_path.read_bytes()

    second = {
        **first,
        "client_whitelist": {
            "extra_domains": ["domain:second.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        updated = pm.save_domain_source_overrides(
            second,
            confirmed=True,
            override_file=override_path,
            backup_dir=backup_dir,
        )
    backup = Path(updated["backup"])
    assert backup.is_file() and backup.read_bytes() == original_bytes
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
    assert load_source_override(override_path)[0] == second

    invalid = {
        **second,
        "client_whitelist": {
            "extra_domains": ["https://invalid.example/path"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    new_bytes = override_path.read_bytes()
    try:
        pm.save_domain_source_overrides(
            invalid,
            confirmed=True,
            override_file=override_path,
            backup_dir=backup_dir,
        )
    except pm.ProtectionManagerError:
        pass
    else:
        raise AssertionError("invalid source edit was persisted")
    assert override_path.read_bytes() == new_bytes


# The editor's original raw digest is a compare-and-swap precondition. A stale
# editor must not overwrite a newer writer's document.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    first = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:first.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    second = {
        **first,
        "client_whitelist": {
            "extra_domains": ["domain:second.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        pm.save_domain_source_overrides(
            first, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
        _, editor_digest = load_source_override(override_path)
        pm.save_domain_source_overrides(
            second, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
        current_bytes = override_path.read_bytes()
        try:
            pm.save_domain_source_overrides(
                first,
                confirmed=True,
                override_file=override_path,
                backup_dir=backup_dir,
                expected_old_digest=editor_digest,
            )
        except pm.ProtectionManagerError as exc:
            assert ("changed while the editor was open" in str(exc)) or ("изменился, пока редактор был открыт" in str(exc))
        else:
            raise AssertionError("stale editor overwrote a newer domain source document")
        assert override_path.read_bytes() == current_bytes


# The typed plan binds both the original file fingerprint and the exact candidate
# bytes. A successful apply returns a verified ActionResult.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    first = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:before.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    candidate = {
        **first,
        "client_whitelist": {
            "extra_domains": ["domain:after.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        pm.save_domain_source_overrides(
            first, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
        _, old_digest = load_source_override(override_path)
        candidate_bytes = pm.yaml.safe_dump(
            candidate, allow_unicode=True, sort_keys=False, default_flow_style=False,
        ).encode("utf-8")
        candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
        plan = ActionPlan.build(
            "routing.sources.edit",
            targets=(PlanTarget(
                resource_id="routing.sources.override",
                ownership="managed",
                expected_state_sha256=old_digest,
            ),),
            preconditions=(
                f"candidate_document_sha256:{candidate_digest}",
                "active_pinned_DLC_checkout_verified",
                "original_override_fingerprint_matches",
            ),
            expected_effects=(
                "Replace only the local Client Whitelist source override.",
                "Mark the generated Client Whitelist artifact as requiring rebuild.",
                "Do not modify Panel templates or firewall state.",
            ),
            confirmation_required=True,
        )
        result = pm.save_domain_source_overrides(
            candidate,
            confirmed=True,
            override_file=override_path,
            backup_dir=backup_dir,
            expected_old_digest=old_digest,
            action_plan=plan,
        )
    assert result.status == ActionStatus.VERIFIED
    assert result.changed is True
    assert "override_sha256_read_back" in result.verified_checks
    assert load_source_override(override_path)[0] == candidate


# A failure after atomic replacement is not reported as an ordinary failure:
# the caller receives a stable recovery reference and the new file is preserved.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    first = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:before.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    candidate = {
        **first,
        "client_whitelist": {
            "extra_domains": ["domain:after.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        pm.save_domain_source_overrides(
            first, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
        _, old_digest = load_source_override(override_path)
        candidate_bytes = pm.yaml.safe_dump(
            candidate, allow_unicode=True, sort_keys=False, default_flow_style=False,
        ).encode("utf-8")
        candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
        plan = ActionPlan.build(
            "routing.sources.edit",
            targets=(PlanTarget(
                resource_id="routing.sources.override",
                ownership="managed",
                expected_state_sha256=old_digest,
            ),),
            preconditions=(
                f"candidate_document_sha256:{candidate_digest}",
                "active_pinned_DLC_checkout_verified",
                "original_override_fingerprint_matches",
            ),
            expected_effects=("Replace only the local Client Whitelist source override.",),
            confirmation_required=True,
        )
        base_manifest = pm._load_generation_manifest(overrides_path=None)
        try:
            with patch.object(pm, "_load_generation_manifest", side_effect=[
                base_manifest, RuntimeError("injected effective-manifest failure"),
            ]):
                pm.save_domain_source_overrides(
                    candidate,
                    confirmed=True,
                    override_file=override_path,
                    backup_dir=backup_dir,
                    expected_old_digest=old_digest,
                    action_plan=plan,
                )
        except pm.DomainSourceRecoveryRequired as exc:
            assert exc.recovery_reference == str(override_path)
        else:
            raise AssertionError("post-replace verification failure was not marked recovery-required")
    assert load_source_override(override_path)[0] == candidate
    assert list(backup_dir.glob("client-whitelist-sources-*.yaml"))



# Two editors opened from the same original fingerprint may race, but only
# one can publish. The second observes the new digest under the same lock.
with tempfile.TemporaryDirectory() as temp:
    from concurrent.futures import ThreadPoolExecutor
    import threading

    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    original = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:original.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    candidates = []
    for domain in ("domain:editor-a.example", "domain:editor-b.example"):
        candidates.append({
            **original,
            "client_whitelist": {
                "extra_domains": [domain],
                "extra_cidrs": ["198.51.100.0/24"],
            },
        })
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        pm.save_domain_source_overrides(
            original, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
    _, shared_digest = load_source_override(override_path)
    barrier = threading.Barrier(2)

    def synchronized_expand(*args, **kwargs):
        barrier.wait(timeout=10)
        return (["youtube.example"], [])

    def attempt(candidate):
        candidate_bytes = pm.yaml.safe_dump(
            candidate, allow_unicode=True, sort_keys=False, default_flow_style=False,
        ).encode("utf-8")
        candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
        plan = ActionPlan.build(
            "routing.sources.edit",
            targets=(PlanTarget(
                resource_id="routing.sources.override",
                ownership="managed",
                expected_state_sha256=shared_digest,
            ),),
            preconditions=(
                f"candidate_document_sha256:{candidate_digest}",
                "active_pinned_DLC_checkout_verified",
                "original_override_fingerprint_matches",
            ),
            expected_effects=("Replace only the local Client Whitelist source override.",),
            confirmation_required=True,
        )
        try:
            return pm.save_domain_source_overrides(
                candidate,
                confirmed=True,
                override_file=override_path,
                backup_dir=backup_dir,
                expected_old_digest=shared_digest,
                action_plan=plan,
            )
        except pm.ProtectionManagerError as exc:
            return exc

    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", side_effect=synchronized_expand):
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, candidates))
    assert sum(getattr(item, "status", None) == ActionStatus.VERIFIED for item in outcomes) == 1
    assert sum(isinstance(item, pm.ProtectionManagerError) for item in outcomes) == 1
    winner = load_source_override(override_path)[0]
    assert winner in candidates
    assert len(list(backup_dir.glob("client-whitelist-sources-*.yaml"))) == 1



# Backup publication handles an existing timestamp/name without overwrite.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source.yaml"
    backup_dir = root / "backups"
    source.write_text("schema_version: 1\n", encoding="utf-8")
    real_link = os.link
    link_attempts = {"count": 0}

    def collide_once(source_path, target_path):
        link_attempts["count"] += 1
        if link_attempts["count"] == 1:
            raise FileExistsError()
        return real_link(source_path, target_path)

    with patch.object(pm.os, "link", side_effect=collide_once):
        backup = pm._backup_domain_source_file(source, backup_dir=backup_dir)
    assert link_attempts["count"] == 2
    assert backup.name.endswith("-1.yaml")
    assert backup.read_bytes() == source.read_bytes()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600


# A backup fsync failure occurs before override publication and leaves no
# published backup or staging file behind.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source.yaml"
    backup_dir = root / "backups"
    source.write_text("schema_version: 1\n", encoding="utf-8")
    try:
        with patch.object(pm.os, "fsync", side_effect=OSError("injected backup fsync failure")):
            pm._backup_domain_source_file(source, backup_dir=backup_dir)
    except OSError:
        pass
    else:
        raise AssertionError("backup fsync failure was ignored")
    assert not list(backup_dir.glob("client-whitelist-sources-*.yaml"))
    assert not list(backup_dir.glob(".client-whitelist-sources.*"))


# A failure before override replacement leaves the old document intact.
with tempfile.TemporaryDirectory() as temp:
    target = Path(temp) / "override.yaml"
    original = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:old.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    candidate = {
        **original,
        "client_whitelist": {
            "extra_domains": ["domain:new.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    write_source_override(original, path=target)
    old_bytes = target.read_bytes()
    try:
        with patch.object(domain_sources_module.os, "replace", side_effect=OSError("injected replace failure")):
            write_source_override(candidate, path=target)
    except OSError:
        pass
    else:
        raise AssertionError("override replace failure was ignored")
    assert target.read_bytes() == old_bytes
    assert not list(target.parent.glob(".override.yaml.*"))


# A read-back I/O failure after os.replace must be normalized to recovery-required.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    override_path = root / "state" / "routing" / "sources" / "client-whitelist-overrides.yaml"
    backup_dir = root / "backups"
    original = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["domain:old.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    candidate = {
        **original,
        "client_whitelist": {
            "extra_domains": ["domain:new.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    fake_data = root / "dlc" / "data"
    fake_data.mkdir(parents=True)
    with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
         patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])):
        pm.save_domain_source_overrides(
            original, confirmed=True, override_file=override_path, backup_dir=backup_dir
        )
    _, old_digest = load_source_override(override_path)
    candidate_bytes = pm.yaml.safe_dump(
        candidate, allow_unicode=True, sort_keys=False, default_flow_style=False,
    ).encode("utf-8")
    candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
    plan = ActionPlan.build(
        "routing.sources.edit",
        targets=(PlanTarget(
            resource_id="routing.sources.override",
            ownership="managed",
            expected_state_sha256=old_digest,
        ),),
        preconditions=(
            f"candidate_document_sha256:{candidate_digest}",
            "active_pinned_DLC_checkout_verified",
            "original_override_fingerprint_matches",
        ),
        expected_effects=("Replace only the local Client Whitelist source override.",),
        confirmation_required=True,
    )
    real_replace = os.replace
    real_read_bytes = Path.read_bytes
    published = {"value": False}

    def replace_and_mark(source_path, target_path):
        real_replace(source_path, target_path)
        if Path(target_path) == override_path:
            published["value"] = True

    def fail_published_read(path):
        if path == override_path and published["value"]:
            raise OSError("injected post-replace read-back failure")
        return real_read_bytes(path)

    try:
        with patch.object(pm, "verify_dlc_checkout", return_value=fake_data), \
             patch.object(pm, "expand_dlc_tags", return_value=(["youtube.example"], [])), \
             patch.object(domain_sources_module.os, "replace", side_effect=replace_and_mark), \
             patch.object(Path, "read_bytes", autospec=True, side_effect=fail_published_read):
            pm.save_domain_source_overrides(
                candidate,
                confirmed=True,
                override_file=override_path,
                backup_dir=backup_dir,
                expected_old_digest=old_digest,
                action_plan=plan,
            )
    except pm.DomainSourceRecoveryRequired as exc:
        assert exc.recovery_reference == str(override_path)
    else:
        raise AssertionError("post-replace read-back I/O failure was not recovery-required")
    assert load_source_override(override_path)[0] == candidate



# If a backup is published but its read-back cannot be verified, preserve it
# for inspection and report failure; never silently delete the published copy.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source.yaml"
    backup_dir = root / "backups"
    source.write_text("schema_version: 1\n", encoding="utf-8")
    real_read_bytes = Path.read_bytes

    def fail_backup_read(path):
        if path.parent == backup_dir and path.name.startswith("client-whitelist-sources-"):
            raise OSError("injected backup read-back failure")
        return real_read_bytes(path)

    try:
        with patch.object(Path, "read_bytes", autospec=True, side_effect=fail_backup_read):
            pm._backup_domain_source_file(source, backup_dir=backup_dir)
    except OSError:
        pass
    else:
        raise AssertionError("backup read-back failure was ignored")
    published_backups = list(backup_dir.glob("client-whitelist-sources-*.yaml"))
    assert len(published_backups) == 1
    assert published_backups[0].read_bytes() == source.read_bytes()
    assert stat.S_IMODE(published_backups[0].stat().st_mode) == 0o600


print("Runtime Client Whitelist domain source tests passed.")
