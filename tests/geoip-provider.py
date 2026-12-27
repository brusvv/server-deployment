#!/usr/bin/env python3
"""Offline regressions for the typed Xray GeoIP provider and protobuf validator."""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import stat
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import routing.geoip_cache as geoip_cache_module  # noqa: E402
import routing.geoip_fs as geoip_fs_module  # noqa: E402
from routing.geoip_cache import (  # noqa: E402
    GeoIPRecoveryRequired, _tx_cleanup_orphaned_stages, _tx_cleanup_resource, _tx_matches, _tx_recover_locked, _tx_restore, _tx_write_backup,
    _tx_write_journal, _tx_write_stage,
)
from routing.geoip_fs import (  # noqa: E402
    GeoIPFilesystemError, GeoIPTransactionFS, open_child_directory, open_directory,
)


from routing.geoip_provider import (  # noqa: E402
    GeoIPProviderError,
    build_geoip_preview_plan,
    XRAY_RULES_REPOSITORY,
    discover_xray_release,
    download_xray_geoip,
    inspect_geoip_database,
    load_provider_config,
    revalidate_geoip_preview_plan,
    validate_provider_artifact,
    validate_provider_document,
    validate_selected_tags,
    write_provider_config,
)


def varint(value: int) -> bytes:
    output = bytearray()
    while value > 0x7F:
        output.append((value & 0x7F) | 0x80)
        value >>= 7
    output.append(value)
    return bytes(output)


def field(number: int, wire: int, value: bytes | int) -> bytes:
    key = varint((number << 3) | wire)
    if wire == 0:
        return key + varint(int(value))
    raw = bytes(value)
    return key + varint(len(raw)) + raw


def cidr(ip: bytes, prefix: int) -> bytes:
    return field(1, 2, ip) + field(2, 0, prefix)


def geoip(code: str, *networks: tuple[bytes, int]) -> bytes:
    body = field(1, 2, code.encode())
    for ip, prefix in networks:
        body += field(2, 2, cidr(ip, prefix))
    return body


database = (
    field(1, 2, geoip("ru", (bytes((203, 0, 113, 0)), 24)))
    + field(1, 2, geoip("private", (bytes((10, 0, 0, 0)), 8), (bytes(16), 128)))
)
inventory = inspect_geoip_database(database)
assert inventory["format"] == "xray-geoiplist-protobuf"
assert inventory["entry_count"] == 2
assert inventory["tags"] == ["private", "ru"]
assert inventory["sha256"] == hashlib.sha256(database).hexdigest()


# Release discovery is read-only and binds metadata, checksum and asset URLs.
asset_url = "https://github.com/XTLS/Xray-rules-dat/releases/download/2026.12.15/geoip-lite.dat"
checksum_url = asset_url + ".sha256sum"
checksum_body = (hashlib.sha256(database).hexdigest() + "  geoip-lite.dat" + chr(10)).encode()
release_body = json.dumps({
    "tag_name": "2026.12.15",
    "draft": False,
    "prerelease": False,
    "published_at": "2026-12-15T00:00:00Z",
    "assets": [
        {"name": "geoip-lite.dat", "size": len(database), "browser_download_url": asset_url},
        {"name": "geoip-lite.dat.sha256sum", "size": len(checksum_body), "browser_download_url": checksum_url},
    ],
}).encode()
remote_payloads = {
    "https://api.github.com/repos/XTLS/Xray-rules-dat/releases/latest": release_body,
    checksum_url: checksum_body,
    asset_url: database,
}


def fake_opener(request, timeout=30):
    assert timeout == 30
    url = request.full_url
    if url not in remote_payloads:
        raise AssertionError(f"unexpected release URL: {url}")
    return io.BytesIO(remote_payloads[url])


discovered = discover_xray_release(edition="lite", opener=fake_opener)
assert discovered["release"] == "2026.12.15"
assert discovered["sha256"] == hashlib.sha256(database).hexdigest()
downloaded, downloaded_meta = download_xray_geoip(discovered, opener=fake_opener)
assert downloaded == database
assert downloaded_meta["tags"] == ["private", "ru"]

base = {
    "schema_version": 1,
    "provider_id": "xray-rules-dat",
    "repository": XRAY_RULES_REPOSITORY,
    "release": "2026.12.15",
    "edition": "lite",
    "asset": "geoip-lite.dat",
    "sha256": hashlib.sha256(database).hexdigest(),
    "tags": ["ru", "private"],
}
assert validate_provider_document(base)["edition"] == "lite"
assert validate_provider_artifact(base, database)["selected_tags"] == ["ru", "private"]
assert validate_selected_tags(["ru"], inventory["tags"]) == ["ru"]

try:
    validate_provider_artifact(dict(base, tags=["missing"]), database)
except GeoIPProviderError as exc:
    assert "absent from the pinned database" in str(exc)
else:
    raise AssertionError("provider artifact accepted a category absent from the pinned database")

for invalid in (
    dict(base, repository="https://github.com/attacker/geoip"),
    dict(base, provider_id=[]),
    dict(base, edition=[]),
    dict(base, edition="full"),
    dict(base, asset="geosite.dat"),
    dict(base, sha256="A" * 64),
    dict(base, tags=["ru", "ru"]),
    dict(base, extra="not-allowed"),
):
    try:
        validate_provider_document(invalid)
    except GeoIPProviderError:
        pass
    else:
        raise AssertionError(f"invalid GeoIP provider document accepted: {invalid}")

try:
    validate_provider_artifact(dict(base, sha256="0" * 64), database)
except GeoIPProviderError as exc:
    assert "SHA-256" in str(exc)
else:
    raise AssertionError("GeoIP checksum mismatch was accepted")

for invalid_raw in (
    b"",
    b"not-a-protobuf",
    field(1, 0, 1),  # GeoIPList entry must be length-delimited
    field(1, 2, geoip("ru", (bytes((1, 2, 3, 4)), 32)) + field(1, 0, 1)),
    field(1, 2, field(1, 2, b"ru")),  # entry lacks CIDR
    field(1, 2, field(1, 2, b"ru") + field(2, 2, cidr(b"123", 24))),
    field(1, 2, geoip("bad tag", (bytes((1, 2, 3, 4)), 32))),
    field(1, 2, geoip("ru", (bytes((1, 2, 3, 4)), 33))),
    field(1, 2, geoip("ru", (bytes((1, 2, 3, 4)), 32)))
    + field(1, 2, geoip("ru", (bytes((5, 6, 7, 8)), 32))),
):
    try:
        inspect_geoip_database(invalid_raw)
    except GeoIPProviderError:
        pass
    else:
        raise AssertionError(f"invalid Xray GeoIPList accepted: {invalid_raw!r}")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "state" / "routing" / "sources" / "geoip-provider.yaml"
    digest = write_provider_config(base, path=path)
    loaded, stored_digest = load_provider_config(path)
    assert loaded == base
    assert digest == stored_digest
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


# Preview plans bind release bytes and both mutable local inputs without writing.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "cache" / "geoip.dat"
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    assert plan["available_tags"] == ["private", "ru"]
    assert plan["selected_tags"] == ["ru"]
    assert plan["current_config_sha256"] is None
    assert plan["current_artifact_sha256"] is None
    assert revalidate_geoip_preview_plan(plan)["valid"] is True
    assert not config_path.exists()
    assert not artifact_path.exists()

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_bytes(b"operator changed target")
    try:
        revalidate_geoip_preview_plan(plan)
    except GeoIPProviderError as exc:
        assert "artifact target changed" in str(exc)
    else:
        raise AssertionError("GeoIP preview accepted a changed artifact target")

    artifact_path.unlink()
    write_provider_config(base, path=config_path)
    try:
        revalidate_geoip_preview_plan(plan)
    except GeoIPProviderError as exc:
        assert "config changed" in str(exc)
    else:
        raise AssertionError("GeoIP preview accepted a changed provider config")

    tampered = dict(plan, selected_tags=["private"])
    try:
        revalidate_geoip_preview_plan(tampered)
    except GeoIPProviderError as exc:
        assert "plan digest is invalid" in str(exc)
    else:
        raise AssertionError("GeoIP preview accepted a modified plan")


# The independent cache transaction publishes only the provider config + managed cache.
from routing.geoip_cache import (  # noqa: E402
    GeoIPRecoveryRequired,
    GeoIPTransactionError,
    apply_geoip_preview_plan,
    recover_geoip_cache_transaction,
)

def _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir):
    state_root = Path(config_path).parents[2]
    for directory in (
        state_root,
        state_root / "routing",
        Path(config_path).parent,
        Path(artifact_path).parent,
        Path(transaction_dir),
    ):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)


_REAL_SCANDIR = os.scandir


def _reject_path_scandir(path):
    if isinstance(path, int):
        return _REAL_SCANDIR(path)
    raise AssertionError("pathname directory scan used")



with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    geosite_config = root / "state" / "routing" / "sources" / "domain-provider.yaml"
    whitelist_state = root / "state" / "client-whitelist" / "generated.txt"
    geosite_config.parent.mkdir(parents=True, exist_ok=True)
    whitelist_state.parent.mkdir(parents=True, exist_ok=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    geosite_config.write_bytes(b"geosite-provider-state-must-remain-byte-identical")
    whitelist_state.write_bytes(b"client-whitelist-state-must-remain-byte-identical")
    geosite_before = geosite_config.read_bytes()
    whitelist_before = whitelist_state.read_bytes()
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    apply_lock_calls = []
    real_apply_lock = GeoIPTransactionFS.acquire_lock

    def track_apply_lock(fs, directory, name):
        apply_lock_calls.append((directory, name))
        return real_apply_lock(fs, directory, name)

    with (
        patch.object(GeoIPTransactionFS, "acquire_lock", track_apply_lock),
        patch.object(geoip_cache_module, "_lock", create=True, side_effect=AssertionError("legacy pathname lock used by apply")),
        patch.object(geoip_cache_module, "_recover_locked", create=True, side_effect=AssertionError("legacy pathname recovery used by apply")),
        patch.object(geoip_cache_module, "_cleanup_orphaned_stages", create=True, side_effect=AssertionError("legacy pathname orphan cleanup used by apply")),
        patch.object(geoip_cache_module, "_read_regular", create=True, side_effect=AssertionError("legacy pathname target read used by apply")),
        patch.object(geoip_cache_module, "_write_stage", create=True, side_effect=AssertionError("legacy pathname stage used by apply")),
        patch.object(geoip_cache_module, "_write_journal", create=True, side_effect=AssertionError("legacy pathname journal used by apply")),
        patch.object(geoip_cache_module, "_restore", create=True, side_effect=AssertionError("legacy pathname restore used by apply")),
        patch.object(geoip_cache_module, "_cleanup", create=True, side_effect=AssertionError("legacy pathname cleanup used by apply")),
        patch.object(os, "scandir", new=_reject_path_scandir),
        patch.object(Path, "lstat", side_effect=AssertionError("pathname lstat used by apply")),
    ):
        result = apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
        )
    assert apply_lock_calls == [("geoip-transactions", "geoip-cache.lock")]
    assert result["committed"] is True
    assert result["runtime_active"] is False
    assert artifact_path.read_bytes() == downloaded
    saved_config, _ = load_provider_config(config_path)
    assert saved_config["tags"] == ["ru"]
    assert artifact_path.stat().st_mode & 0o777 == 0o600
    assert config_path.stat().st_mode & 0o777 == 0o600
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()
    assert geosite_config.read_bytes() == geosite_before
    assert whitelist_state.read_bytes() == whitelist_before

    # A state-root pathname swap after the root FD is pinned cannot redirect apply.
    swap_root = root / "swap-state"
    swap_config = swap_root / "routing" / "sources" / "geoip-provider.yaml"
    swap_artifact = swap_root / "routing" / "cache" / "geoip.dat"
    swap_tx = swap_root / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(swap_config, swap_artifact, swap_tx)
    write_provider_config(base, path=swap_config)
    swap_artifact.write_bytes(b"root-swap-original-cache")
    os.chmod(swap_artifact, 0o600)
    swap_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=swap_config, artifact_path=swap_artifact,
    )
    pinned_root = root / "swap-state-pinned"
    outside_root = root / "outside-state"
    outside_root.mkdir(mode=0o700)
    original_open_child = geoip_fs_module.open_child_directory
    swapped = {"done": False}

    def swap_state_root_after_pin(parent_fd, name, **kwargs):
        if name == "routing" and not swapped["done"]:
            swap_root.rename(pinned_root)
            swap_root.symlink_to(outside_root, target_is_directory=True)
            swapped["done"] = True
        return original_open_child(parent_fd, name, **kwargs)

    with patch.object(geoip_fs_module, "open_child_directory", new=swap_state_root_after_pin):
        swap_result = apply_geoip_preview_plan(
            swap_plan, discovered, downloaded, transaction_dir=swap_tx,
        )
    assert swapped["done"]
    assert swap_result["committed"] is True
    assert (pinned_root / "routing" / "cache" / "geoip.dat").read_bytes() == downloaded
    assert (pinned_root / "routing" / "sources" / "geoip-provider.yaml").is_file()
    assert swap_root.is_symlink()
    assert not (outside_root / "routing").exists()

    # Every descriptor, including the lock, is closed after an apply failure.
    close_config = root / "close-state" / "routing" / "sources" / "geoip-provider.yaml"
    close_artifact = root / "close-state" / "routing" / "cache" / "geoip.dat"
    close_tx = root / "close-state" / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(close_config, close_artifact, close_tx)
    write_provider_config(base, path=close_config)
    close_artifact.write_bytes(b"fd-close-original-cache")
    os.chmod(close_artifact, 0o600)
    close_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=close_config, artifact_path=close_artifact,
    )
    captured_fds = []
    real_acquire_lock = GeoIPTransactionFS.acquire_lock

    def capture_apply_fds(fs, directory, name):
        lock_fd = real_acquire_lock(fs, directory, name)
        captured_fds.extend(fs._fds.values())
        captured_fds.append(lock_fd)
        return lock_fd

    with (
        patch.object(GeoIPTransactionFS, "acquire_lock", new=capture_apply_fds),
        patch.object(
            geoip_cache_module, "_tx_validate_targets",
            side_effect=RuntimeError("injected failure after pinned lock acquisition"),
        ),
    ):
        try:
            apply_geoip_preview_plan(close_plan, discovered, downloaded, transaction_dir=close_tx)
        except RuntimeError as exc:
            assert "injected failure" in str(exc)
        else:
            raise AssertionError("injected apply failure was not propagated")
    assert captured_fds
    for descriptor in captured_fds:
        try:
            os.fstat(descriptor)
        except OSError:
            pass
        else:
            raise AssertionError(f"GeoIP descriptor leaked after apply failure: {descriptor}")

    # A plan cannot overwrite either target after a concurrent change.
    try:
        apply_geoip_preview_plan(geoip_plan, discovered, downloaded, transaction_dir=transaction_dir)
    except GeoIPProviderError as exc:
        assert "changed after preview" in str(exc)
    else:
        raise AssertionError("GeoIP apply accepted stale config/cache state")

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )

    class SimulatedProcessCrash(BaseException):
        pass

    def crash_after_first_replace(checkpoint: str) -> None:
        if checkpoint == "config_published":
            raise SimulatedProcessCrash()

    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
            fault_hook=crash_after_first_replace,
        )
    except SimulatedProcessCrash:
        pass
    else:
        raise AssertionError("GeoIP fault injection did not interrupt publication")

    journal = transaction_dir / "geoip-cache.transaction.json"
    assert journal.exists(), "durable journal must survive an interrupted transaction"
    assert config_path.exists(), "first target replacement should have happened before simulated crash"
    assert not artifact_path.exists(), "second target must remain unpublished after simulated crash"
    recovered = recover_geoip_cache_transaction(
        config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
    )
    assert recovered["recovered"] is True
    assert not config_path.exists()
    assert not artifact_path.exists()
    assert not journal.exists()

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"operator-cache")
    os.chmod(artifact_path, 0o600)
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()

    def fail_after_second_replace(checkpoint: str) -> None:
        if checkpoint == "artifact_published":
            raise RuntimeError("injected post-replace failure")

    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
            fault_hook=fail_after_second_replace,
        )
    except GeoIPTransactionError as exc:
        assert "original config/cache restored" in str(exc)
    else:
        raise AssertionError("GeoIP transaction did not report injected failure")
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    os.link(config_path, artifact_path)
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
        )
    except GeoIPTransactionError as exc:
        assert "hard-link aliases" in str(exc)
    else:
        raise AssertionError("GeoIP apply accepted a hard-link alias")

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    symlink_target = root / "state" / "routing" / "cache" / "real.dat"
    symlink_target.write_bytes(b"unmanaged")
    artifact_path.symlink_to(symlink_target)
    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
        )
    except GeoIPTransactionError as exc:
        assert "regular file" in str(exc) or "Cannot open" in str(exc)
    else:
        raise AssertionError("GeoIP apply accepted a symlink cache target")


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )

    def fail_during_committed_cleanup(checkpoint: str) -> None:
        if checkpoint == "committed":
            raise RuntimeError("injected cleanup interruption")

    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
            fault_hook=fail_during_committed_cleanup,
        )
    except GeoIPRecoveryRequired as exc:
        assert "committed" in str(exc)
    else:
        raise AssertionError("GeoIP transaction hid a committed cleanup failure")

    journal = transaction_dir / "geoip-cache.transaction.json"
    assert journal.exists()
    assert artifact_path.read_bytes() == downloaded
    committed_config, _ = load_provider_config(config_path)
    assert committed_config["tags"] == ["ru"]
    recover_geoip_cache_transaction(
        config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
    )
    assert artifact_path.read_bytes() == downloaded
    assert not journal.exists()


# A COMMITTED journal rename followed by directory-fsync failure is still a commit
# when the visible journal and both published targets verify through the pinned context.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"committed-journal-fsync-original-cache")
    os.chmod(artifact_path, 0o600)
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_fsync_dir = GeoIPTransactionFS.fsync_directory
    tx_fsyncs = {"count": 0}
    injected = {"done": False}

    def fail_committed_journal_directory_fsync(fs, directory):
        if directory == "geoip-transactions":
            tx_fsyncs["count"] += 1
            if tx_fsyncs["count"] == 10 and not injected["done"]:
                injected["done"] = True
                raise OSError("injected COMMITTED journal directory fsync failure")
        return real_fsync_dir(fs, directory)

    with patch.object(
        GeoIPTransactionFS, "fsync_directory",
        new=fail_committed_journal_directory_fsync,
    ):
        result = apply_geoip_preview_plan(
            plan, discovered, downloaded, transaction_dir=transaction_dir,
        )

    assert injected["done"], "COMMITTED journal durability fault was not reached"
    assert result["committed"] is True
    assert artifact_path.read_bytes() == downloaded
    committed_config, _ = load_provider_config(config_path)
    assert committed_config["tags"] == ["ru"]
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    geoip_plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )

    def concurrent_writer_during_staging(checkpoint: str) -> None:
        if checkpoint == "artifact_staged":
            artifact_path.write_bytes(b"concurrent operator update")

    try:
        apply_geoip_preview_plan(
            geoip_plan, discovered, downloaded,
            transaction_dir=transaction_dir,
            fault_hook=concurrent_writer_during_staging,
        )
    except GeoIPTransactionError as exc:
        assert "changed while staging" in str(exc)
    else:
        raise AssertionError("GeoIP apply overwrote a target changed during staging")
    assert artifact_path.read_bytes() == b"concurrent operator update"
    assert not config_path.exists()
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()



with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    stale = config_path.parent / (".geoip-provider.yaml." + "a" * 32 + ".stage.orphan")
    fresh = config_path.parent / (".geoip-provider.yaml." + "b" * 32 + ".backup")
    unrelated = config_path.parent / ".geoip-provider.yaml.operator-note"
    stale.write_bytes(b"orphan stage")
    os.chmod(stale, 0o600)
    fresh.write_bytes(b"recent backup")
    os.chmod(fresh, 0o600)
    unrelated.write_bytes(b"operator data")
    old = __import__("time").time() - 48 * 60 * 60
    os.utime(stale, (old, old))
    with GeoIPTransactionFS(root / "state") as fs:
        removed = _tx_cleanup_orphaned_stages(fs)
    assert removed == 1
    assert not stale.exists()
    assert fresh.exists()
    assert unrelated.exists()



# Crash matrix: every durable pre-commit phase must recover the original pair.
for crash_point in ("prepared", "applying", "config_published", "artifact_published"):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
        artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
        transaction_dir = root / "state" / "routing" / "geoip-transactions"
        config_path.parent.mkdir(parents=True)
        _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        write_provider_config(base, path=config_path)
        artifact_path.write_bytes(b"pre-transaction cache bytes")
        os.chmod(artifact_path, 0o600)
        before_config = config_path.read_bytes()
        before_artifact = artifact_path.read_bytes()
        plan = build_geoip_preview_plan(
            discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
        )

        class CrashAtDurableBoundary(BaseException):
            pass

        def crash_at_boundary(checkpoint: str) -> None:
            if checkpoint == crash_point:
                raise CrashAtDurableBoundary(checkpoint)

        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded,
                transaction_dir=transaction_dir,
                fault_hook=crash_at_boundary,
            )
        except CrashAtDurableBoundary:
            pass
        else:
            raise AssertionError(f"fault injection did not interrupt at {crash_point}")

        journal = transaction_dir / "geoip-cache.transaction.json"
        assert journal.is_file(), f"{crash_point}: durable journal must remain"
        recover_geoip_cache_transaction(
            config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
        )
        assert config_path.read_bytes() == before_config, f"{crash_point}: config not restored"
        assert artifact_path.read_bytes() == before_artifact, f"{crash_point}: cache not restored"
        assert not journal.exists(), f"{crash_point}: recovered journal was not cleaned"



# The orphan cleaner also has a hard total-entry budget, not only a match budget.

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    late_candidate = config_path.parent / ("." + config_path.name + "." + "c" * 32 + ".stage")
    late_candidate.write_bytes(b"must remain outside scan budget")
    os.chmod(late_candidate, 0o600)
    old = __import__("time").time() - 48 * 60 * 60
    os.utime(late_candidate, (old, old))

    real_list_names = GeoIPTransactionFS.list_names

    def bounded_list_names(fs, directory, *, limit=None):
        if directory == "sources":
            assert limit == geoip_cache_module._MAX_DIRECTORY_ENTRIES_SCANNED
            return [
                *(f"unrelated-{i}" for i in range(geoip_cache_module._MAX_DIRECTORY_ENTRIES_SCANNED)),
                late_candidate.name,
            ][:limit]
        return real_list_names(fs, directory, limit=limit)

    with patch.object(GeoIPTransactionFS, "list_names", new=bounded_list_names):
        with GeoIPTransactionFS(root / "state") as fs:
            removed = _tx_cleanup_orphaned_stages(fs)
    assert removed == 0
    assert late_candidate.exists(), "candidate beyond total scan budget must not be inspected"

print("Xray GeoIP provider contract and protobuf validation passed.")


# Adversarial journal documents must fail closed before touching either target.
class JournalCrash(BaseException):
    pass


def _mutate_bad_journal(document, case):
    if case == "extra_top_level":
        document["operator_note"] = "unexpected"
    elif case == "extra_entry":
        document["config"]["unexpected"] = "value"
    elif case == "unsafe_backup_suffix":
        document["config"]["backup_name"] += ".unexpected"
    elif case == "unsafe_stage_name":
        document["config"]["stage_name"] = "../outside"
    elif case == "backup_for_absent_before":
        document["config"]["backup_name"] = ".geoip-provider.yaml." + document["operation_id"] + ".backup"
    elif case == "backup_name_mismatch":
        document["config"]["backup_name"] = ".geoip-provider.yaml." + document["operation_id"] + ".stage"
    elif case == "boolean_schema_version":
        document["schema_version"] = True
    elif case == "non_string_phase":
        document["phase"] = []
    elif case == "prepared_missing_config_stage":
        document["config"]["stage_name"] = None
    elif case == "committed_with_remaining_stage":
        document["phase"] = "COMMITTED"
    else:
        raise AssertionError(f"unknown malformed journal case: {case}")


for malformed_case in (
    "extra_top_level",
    "extra_entry",
    "unsafe_backup_suffix",
    "unsafe_stage_name",
    "backup_for_absent_before",
    "backup_name_mismatch",
    "boolean_schema_version",
    "non_string_phase",
    "prepared_missing_config_stage",
    "committed_with_remaining_stage",
):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
        artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
        transaction_dir = root / "state" / "routing" / "geoip-transactions"
        config_path.parent.mkdir(parents=True)
        _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        if malformed_case != "backup_for_absent_before":
            write_provider_config(base, path=config_path)
            artifact_path.write_bytes(b"pre-existing geoip cache")
            os.chmod(artifact_path, 0o600)
        before_config = config_path.read_bytes() if config_path.exists() else None
        before_artifact = artifact_path.read_bytes() if artifact_path.exists() else None
        plan = build_geoip_preview_plan(
            discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
        )

        def interrupt_after_prepare(checkpoint):
            if checkpoint == "prepared":
                raise JournalCrash()

        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded,
                transaction_dir=transaction_dir,
                fault_hook=interrupt_after_prepare,
            )
        except JournalCrash:
            pass
        else:
            raise AssertionError("journal fixture did not stop after PREPARED")

        journal = transaction_dir / "geoip-cache.transaction.json"
        malformed = json.loads(journal.read_text(encoding="utf-8"))
        _mutate_bad_journal(malformed, malformed_case)
        journal.write_text(json.dumps(malformed), encoding="utf-8")

        try:
            recover_geoip_cache_transaction(
                config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
            )
        except GeoIPRecoveryRequired:
            pass
        else:
            raise AssertionError(f"recovery accepted malformed journal: {malformed_case}")

        assert (config_path.read_bytes() if config_path.exists() else None) == before_config, malformed_case
        assert (artifact_path.read_bytes() if artifact_path.exists() else None) == before_artifact, malformed_case
        assert journal.is_file(), f"malformed journal must be preserved: {malformed_case}"


# Publication rename failures at either target must restore the exact original pair.
for failed_target in ("config", "artifact"):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
        artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
        transaction_dir = root / "state" / "routing" / "geoip-transactions"
        config_path.parent.mkdir(parents=True)
        _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        write_provider_config(base, path=config_path)
        artifact_path.write_bytes(b"rename-fault-original-cache")
        os.chmod(artifact_path, 0o600)
        before_config = config_path.read_bytes()
        before_artifact = artifact_path.read_bytes()
        plan = build_geoip_preview_plan(
            discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
        )
        real_replace = GeoIPTransactionFS.replace
        target_directory = "sources" if failed_target == "config" else "cache"
        target_name = "geoip-provider.yaml" if failed_target == "config" else "geoip.dat"
        injected = {"done": False}

        def fail_target_stage_rename(fs, source_directory, source_name, destination_directory, destination_name):
            if (
                not injected["done"]
                and destination_directory == target_directory
                and destination_name == target_name
                and ".stage." in source_name
            ):
                injected["done"] = True
                raise OSError(f"injected {failed_target} target rename failure")
            return real_replace(fs, source_directory, source_name, destination_directory, destination_name)

        with patch.object(GeoIPTransactionFS, "replace", new=fail_target_stage_rename):
            try:
                apply_geoip_preview_plan(
                    plan, discovered, downloaded, transaction_dir=transaction_dir,
                )
            except GeoIPTransactionError as exc:
                assert "original config/cache restored" in str(exc), str(exc)
            else:
                raise AssertionError(f"GeoIP transaction ignored {failed_target} rename failure")

        assert injected["done"], f"{failed_target} target rename fault was not reached"
        assert config_path.read_bytes() == before_config
        assert artifact_path.read_bytes() == before_artifact
        assert not (transaction_dir / "geoip-cache.transaction.json").exists()


# A target-file fsync failure after publication must also roll back both resources.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"fsync-fault-original-cache")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_fsync_file = GeoIPTransactionFS.fsync_file
    injected = {"done": False}

    def fail_first_published_target_fsync(fs, directory, name):
        if (directory, name) in (("sources", "geoip-provider.yaml"), ("cache", "geoip.dat")) and not injected["done"]:
            injected["done"] = True
            raise OSError("injected published target fsync failure")
        return real_fsync_file(fs, directory, name)

    with patch.object(GeoIPTransactionFS, "fsync_file", new=fail_first_published_target_fsync):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPTransactionError as exc:
            assert "original config/cache restored" in str(exc), str(exc)
        else:
            raise AssertionError("GeoIP transaction ignored target-file fsync failure")

    assert injected["done"]
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()


# A directory-fsync failure after backup rename must not orphan an unjournaled backup.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"directory-fsync-original-cache")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_fsync_dir = GeoIPTransactionFS.fsync_directory
    fsync_count = {"sources": 0}
    injected = {"done": False}

    def fail_backup_directory_fsync(fs, directory):
        if directory == "sources":
            fsync_count["sources"] += 1
            if fsync_count["sources"] == 2 and not injected["done"]:
                injected["done"] = True
                raise OSError("injected backup directory fsync failure")
        return real_fsync_dir(fs, directory)

    with patch.object(GeoIPTransactionFS, "fsync_directory", new=fail_backup_directory_fsync):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except OSError as exc:
            assert "backup directory fsync" in str(exc)
        else:
            raise AssertionError("GeoIP transaction ignored backup directory fsync failure")

    assert injected["done"]
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()
    assert not list(config_path.parent.glob(f".{config_path.name}.*.backup")), (
        "backup renamed before a failed directory fsync must be tracked and cleaned"
    )


# A real backup-unlink failure after COMMITTED preserves the committed pair and journal.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"cleanup-unlink-original-cache")
    os.chmod(artifact_path, 0o600)
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_unlink = GeoIPTransactionFS.unlink
    injected = {"done": False}

    def fail_one_backup_unlink(fs, directory, name, *, missing_ok=False):
        if name.endswith(".backup") and not injected["done"]:
            injected["done"] = True
            raise PermissionError("injected backup unlink failure")
        return real_unlink(fs, directory, name, missing_ok=missing_ok)

    with patch.object(GeoIPTransactionFS, "unlink", new=fail_one_backup_unlink):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPRecoveryRequired as exc:
            assert "cleanup remains pending" in str(exc)
        else:
            raise AssertionError("GeoIP transaction hid a backup unlink failure")

    journal = transaction_dir / "geoip-cache.transaction.json"
    assert injected["done"]
    assert journal.is_file()
    assert artifact_path.read_bytes() == downloaded
    committed_config, _ = load_provider_config(config_path)
    assert committed_config["tags"] == ["ru"]
    recovered = recover_geoip_cache_transaction(
        config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
    )
    assert recovered["recovered"] is True
    assert not journal.exists()
    assert artifact_path.read_bytes() == downloaded


# PREPARED journal failure before atomic replacement cleans unjournaled stages/backups.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"prepared-journal-before-rename-cache")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_replace = GeoIPTransactionFS.replace
    injected = {"done": False}
    journal = transaction_dir / "geoip-cache.transaction.json"

    def fail_prepared_journal_replace(fs, source_directory, source_name, destination_directory, destination_name):
        if destination_directory == "geoip-transactions" and destination_name == journal.name and not injected["done"]:
            injected["done"] = True
            raise OSError("injected PREPARED journal replace failure")
        return real_replace(fs, source_directory, source_name, destination_directory, destination_name)

    with patch.object(GeoIPTransactionFS, "replace", new=fail_prepared_journal_replace):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPTransactionError as exc:
            assert "PREPARED journal could not be published" in str(exc)
        else:
            raise AssertionError("GeoIP transaction ignored PREPARED journal replace failure")

    assert injected["done"]
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not journal.exists()
    assert not list(config_path.parent.glob(f".{config_path.name}.*.backup"))
    assert not list(config_path.parent.glob(f".{config_path.name}.*.stage.*"))
    assert not list(artifact_path.parent.glob(f".{artifact_path.name}.*.backup"))
    assert not list(artifact_path.parent.glob(f".{artifact_path.name}.*.stage.*"))


# PREPARED journal replacement followed by directory-fsync failure must preserve
# the published journal and recovery material, then recover the original pair.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"prepared-journal-after-rename-cache")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_fsync_dir = GeoIPTransactionFS.fsync_directory
    tx_fsyncs = {"count": 0}
    injected = {"done": False}
    journal = transaction_dir / "geoip-cache.transaction.json"

    def fail_prepared_journal_directory_fsync(fs, directory):
        if directory == "geoip-transactions":
            tx_fsyncs["count"] += 1
            if tx_fsyncs["count"] == 2 and not injected["done"]:
                injected["done"] = True
                raise OSError("injected PREPARED journal directory fsync failure")
        return real_fsync_dir(fs, directory)

    with patch.object(GeoIPTransactionFS, "fsync_directory", new=fail_prepared_journal_directory_fsync):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPRecoveryRequired as exc:
            assert "durability is uncertain" in str(exc)
        else:
            raise AssertionError("GeoIP transaction hid PREPARED journal durability failure")

    assert injected["done"]
    assert journal.is_file()
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    recovered = recover_geoip_cache_transaction(
        config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
    )
    assert recovered["recovered"] is True
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not journal.exists()


# The dedicated transaction lock serializes recovery against a concurrent caller.
import threading  # noqa: E402

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    for private_dir in (root / "state", root / "state" / "routing", config_path.parent, artifact_path.parent):
        os.chmod(private_dir, 0o700)
    held_fs = GeoIPTransactionFS(root / "state")
    held_lock_fd = held_fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
    lock_attempted = threading.Event()
    recovery_finished = threading.Event()
    worker_errors = []
    real_flock = geoip_cache_module.fcntl.flock
    worker_thread_id = {"value": None}

    def observe_lock_attempt(fd, operation):
        if (
            threading.get_ident() == worker_thread_id["value"]
            and operation == geoip_cache_module.fcntl.LOCK_EX
        ):
            lock_attempted.set()
        return real_flock(fd, operation)

    def concurrent_recovery():
        worker_thread_id["value"] = threading.get_ident()
        try:
            recover_geoip_cache_transaction(
                config_path=config_path,
                artifact_path=artifact_path,
                transaction_dir=transaction_dir,
            )
        except Exception as exc:
            worker_errors.append(exc)
        finally:
            recovery_finished.set()

    worker = threading.Thread(target=concurrent_recovery, daemon=True)
    released = False
    try:
        with patch.object(geoip_cache_module.fcntl, "flock", side_effect=observe_lock_attempt):
            worker.start()  # only now can its lock attempt be observed
            assert lock_attempted.wait(5), "concurrent recovery did not attempt the transaction lock"
            assert not recovery_finished.is_set(), "recovery bypassed an already-held transaction lock"
            real_flock(held_lock_fd, geoip_cache_module.fcntl.LOCK_UN)
            os.close(held_lock_fd)
            released = True
            worker.join(5)
            assert not worker.is_alive(), "recovery did not resume after lock release"
    finally:
        if not released:
            real_flock(held_lock_fd, geoip_cache_module.fcntl.LOCK_UN)
            os.close(held_lock_fd)
            released = True
            worker.join(5)
        held_fs.close()
    assert recovery_finished.is_set()
    assert not worker_errors, f"concurrent recovery failed after lock release: {worker_errors!r}"


# APPLYING journal replacement failure reconciles the already-durable PREPARED journal.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"applying-journal-replace-original")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    journal = transaction_dir / "geoip-cache.transaction.json"
    real_replace = GeoIPTransactionFS.replace
    journal_replacements = {"count": 0}

    def fail_applying_journal_replace(fs, source_directory, source_name, destination_directory, destination_name):
        if destination_directory == "geoip-transactions" and destination_name == journal.name:
            journal_replacements["count"] += 1
            if journal_replacements["count"] == 2:
                raise OSError("injected APPLYING journal replace failure")
        return real_replace(fs, source_directory, source_name, destination_directory, destination_name)

    with patch.object(GeoIPTransactionFS, "replace", new=fail_applying_journal_replace):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPTransactionError as exc:
            assert "APPLYING journal update failed before target publication" in str(exc)
        else:
            raise AssertionError("GeoIP transaction ignored APPLYING journal replace failure")

    assert journal_replacements["count"] == 2, "APPLYING replacement fault was not reached after PREPARED"
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not journal.exists()


# APPLYING journal directory-fsync failure reconciles the visible APPLYING record.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"applying-journal-fsync-original")
    os.chmod(artifact_path, 0o600)
    before_config = config_path.read_bytes()
    before_artifact = artifact_path.read_bytes()
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )
    real_fsync_dir = GeoIPTransactionFS.fsync_directory
    tx_fsyncs = {"count": 0}

    def fail_applying_journal_directory_fsync(fs, directory):
        if directory == "geoip-transactions":
            tx_fsyncs["count"] += 1
            if tx_fsyncs["count"] == 4:
                raise OSError("injected APPLYING journal directory fsync failure")
        return real_fsync_dir(fs, directory)

    with patch.object(GeoIPTransactionFS, "fsync_directory", new=fail_applying_journal_directory_fsync):
        try:
            apply_geoip_preview_plan(
                plan, discovered, downloaded, transaction_dir=transaction_dir,
            )
        except GeoIPTransactionError as exc:
            assert "APPLYING journal update failed before target publication" in str(exc)
        else:
            raise AssertionError("GeoIP transaction hid APPLYING journal fsync failure")

    assert tx_fsyncs["count"] >= 3, "rollback journal was not durably written"
    assert config_path.read_bytes() == before_config
    assert artifact_path.read_bytes() == before_artifact
    assert not (transaction_dir / "geoip-cache.transaction.json").exists()


# The transaction lock rejects a hard-link alias before chmod can affect its peer.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    transaction_dir.mkdir(parents=True, exist_ok=True)
    for private_dir in (root / "state", root / "state" / "routing", config_path.parent, artifact_path.parent, transaction_dir):
        os.chmod(private_dir, 0o700)
    external_file = root / "state" / "operator-owned-file"
    external_file.write_bytes(b"must-not-be-chmodded-through-lock-alias")
    os.chmod(external_file, 0o640)
    lock_path = transaction_dir / "geoip-cache.lock"
    os.link(external_file, lock_path)
    try:
        recover_geoip_cache_transaction(
            config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
        )
    except GeoIPTransactionError as exc:
        assert "single-link and private" in str(exc)
    else:
        raise AssertionError("GeoIP transaction accepted a hard-linked lock file")
    assert external_file.read_bytes() == b"must-not-be-chmodded-through-lock-alias"
    assert external_file.stat().st_mode & 0o777 == 0o640
    assert external_file.stat().st_nlink == 2


# The journal reader rejects a hard-linked metadata file without touching it.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    transaction_dir.mkdir(parents=True, exist_ok=True)
    for private_dir in (root / "state", root / "state" / "routing", config_path.parent, artifact_path.parent, transaction_dir):
        os.chmod(private_dir, 0o700)
    external_file = root / "state" / "operator-journal-copy"
    external_file.write_bytes(b'{"operator":"data"}')
    os.chmod(external_file, 0o600)
    journal = transaction_dir / "geoip-cache.transaction.json"
    os.link(external_file, journal)
    try:
        recover_geoip_cache_transaction(
            config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
        )
    except GeoIPRecoveryRequired as exc:
        assert "single-link and private" in str(exc)
    else:
        raise AssertionError("GeoIP recovery accepted a hard-linked journal")
    assert external_file.read_bytes() == b'{"operator":"data"}'
    assert external_file.stat().st_nlink == 2
    assert journal.is_file()


# A hard-linked rollback backup is never used to overwrite a changed target.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    config_path = root / "state" / "routing" / "sources" / "geoip-provider.yaml"
    artifact_path = root / "state" / "routing" / "cache" / "geoip.dat"
    transaction_dir = root / "state" / "routing" / "geoip-transactions"
    config_path.parent.mkdir(parents=True)
    _ensure_private_geoip_layout(config_path, artifact_path, transaction_dir)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    write_provider_config(base, path=config_path)
    artifact_path.write_bytes(b"hard-linked-backup-original-cache")
    os.chmod(artifact_path, 0o600)
    plan = build_geoip_preview_plan(
        discovered, downloaded, ["ru"], config_path=config_path, artifact_path=artifact_path,
    )

    class BackupAliasCrash(BaseException):
        pass

    def stop_after_prepared(checkpoint):
        if checkpoint == "prepared":
            raise BackupAliasCrash()

    try:
        apply_geoip_preview_plan(
            plan, discovered, downloaded,
            transaction_dir=transaction_dir, fault_hook=stop_after_prepared,
        )
    except BackupAliasCrash:
        pass
    else:
        raise AssertionError("GeoIP transaction did not stop after PREPARED")

    journal = transaction_dir / "geoip-cache.transaction.json"
    document = json.loads(journal.read_text(encoding="utf-8"))
    # PREPARED means no target publication may have begun. Advance the fixture
    # to APPLYING so recovery must consult the rollback backup after mutation.
    document["phase"] = "APPLYING"
    with GeoIPTransactionFS(root / "state") as fs:
        _tx_write_journal(fs, document)
    backup = config_path.parent / document["config"]["backup_name"]
    external_backup_alias = root / "state" / "operator-backup-copy"
    os.link(backup, external_backup_alias)
    config_path.write_bytes(b"changed target forces backup restore")
    try:
        recover_geoip_cache_transaction(
            config_path=config_path, artifact_path=artifact_path, transaction_dir=transaction_dir,
        )
    except GeoIPRecoveryRequired as exc:
        assert "single-link and private" in str(exc)
    else:
        raise AssertionError("GeoIP recovery used a hard-linked rollback backup")
    assert config_path.read_bytes() == b"changed target forces backup restore"
    assert external_backup_alias.read_bytes() == backup.read_bytes()
    assert backup.exists()
    assert journal.exists()


# The filesystem root is also the final component when used as a path.
# It must not bypass private-directory validation merely because the walk is empty.
try:
    open_directory(Path("/"), private=True)
except GeoIPFilesystemError:
    pass
else:
    raise AssertionError("GeoIP private-directory validation accepted the filesystem root")


# Descriptor-relative traversal pins the directory inode across pathname swaps.
with tempfile.TemporaryDirectory(prefix="geoip-dirfd-") as temp:
    root = Path(temp)
    state = root / "state"
    routing = state / "routing"
    moved = state / "routing-pinned"
    outside = root / "outside"
    routing.mkdir(parents=True, mode=0o700)
    outside.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    os.chmod(routing, 0o700)
    os.chmod(outside, 0o700)

    routing_fd = open_directory(routing, private=True)
    try:
        routing.rename(moved)
        routing.symlink_to(outside, target_is_directory=True)
        pinned_fd = os.open(
            "created-through-pinned-fd",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=routing_fd,
        )
        try:
            os.write(pinned_fd, b"pinned-directory")
            os.fsync(pinned_fd)
        finally:
            os.close(pinned_fd)
        assert (moved / "created-through-pinned-fd").read_bytes() == b"pinned-directory"
        assert not (outside / "created-through-pinned-fd").exists()
    finally:
        os.close(routing_fd)

    try:
        open_directory(routing / "child", create=True, private=True)
    except GeoIPFilesystemError:
        pass
    else:
        raise AssertionError("GeoIP directory traversal followed a substituted parent symlink")

# Child directories are created and opened relative to the pinned parent FD.
with tempfile.TemporaryDirectory(prefix="geoip-child-dirfd-") as temp:
    root = Path(temp)
    parent = root / "state"
    parent.mkdir(mode=0o700)
    os.chmod(parent, 0o700)
    parent_fd = open_directory(parent, private=True)
    child_fd = -1
    try:
        child_fd = open_child_directory(parent_fd, "transactions", create=True, private=True)
        child_info = os.fstat(child_fd)
        assert child_info.st_uid == os.geteuid()
        assert child_info.st_mode & 0o077 == 0
    finally:
        if child_fd >= 0:
            os.close(child_fd)
        os.close(parent_fd)



# Replacing the state-root pathname after its FD is pinned must not redirect
# constructor traversal into the replacement directory.
with tempfile.TemporaryDirectory(prefix="geoip-root-swap-") as temp:
    root = Path(temp)
    state = root / "state"
    pinned_state = root / "state-pinned"
    outside = root / "outside"
    state.mkdir(mode=0o700)
    outside.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    os.chmod(outside, 0o700)
    original_open_child = geoip_fs_module.open_child_directory
    swapped = [False]

    def swap_state_before_routing(parent_fd, name, **kwargs):
        if name == "routing" and not swapped[0]:
            state.rename(pinned_state)
            state.symlink_to(outside, target_is_directory=True)
            swapped[0] = True
        return original_open_child(parent_fd, name, **kwargs)

    with patch.object(
        geoip_fs_module, "open_child_directory",
        side_effect=swap_state_before_routing,
    ):
        with GeoIPTransactionFS(state) as fs:
            probe_fd = fs.create_exclusive("cache", "root-swap-probe")
            os.close(probe_fd)

    assert swapped[0]
    assert (pinned_state / "routing" / "cache" / "root-swap-probe").is_file()
    assert not (outside / "routing").exists()


# A failed constructor must close every descriptor acquired before the failure.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-init-failure-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    original_open_child = geoip_fs_module.open_child_directory
    acquired_fds = []
    calls = [0]

    def fail_during_child_open(parent_fd, name, **kwargs):
        calls[0] += 1
        if calls[0] == 3:
            raise GeoIPFilesystemError("injected constructor child-open failure")
        child_fd = original_open_child(parent_fd, name, **kwargs)
        acquired_fds.append(child_fd)
        return child_fd

    try:
        with patch.object(
            geoip_fs_module, "open_child_directory",
            side_effect=fail_during_child_open,
        ):
            GeoIPTransactionFS(state)
    except GeoIPFilesystemError as exc:
        assert "injected constructor" in str(exc)
    else:
        raise AssertionError("GeoIP transaction filesystem accepted injected initialization failure")

    assert len(acquired_fds) == 2
    for acquired_fd in acquired_fds:
        try:
            os.fstat(acquired_fd)
        except OSError:
            pass
        else:
            raise AssertionError("GeoIP transaction filesystem leaked a descriptor after initialization failure")


# One transaction context pins routing and all managed child directories.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    outside = root / "outside"
    outside.mkdir(mode=0o700)
    os.chmod(outside, 0o700)
    with GeoIPTransactionFS(state) as fs:
        routing = state / "routing"
        pinned_routing = state / "routing-pinned"
        routing.rename(pinned_routing)
        routing.symlink_to(outside, target_is_directory=True)

        cache = pinned_routing / "cache"
        pinned_cache = pinned_routing / "cache-pinned"
        cache.rename(pinned_cache)
        cache.symlink_to(outside, target_is_directory=True)

        fd = fs.create_exclusive("cache", "dirfd-transaction-probe")
        try:
            os.write(fd, b"transaction-context")
            os.fsync(fd)
        finally:
            os.close(fd)
        assert (pinned_cache / "dirfd-transaction-probe").read_bytes() == b"transaction-context"
        assert not (outside / "dirfd-transaction-probe").exists()

        tx_dir = pinned_routing / "geoip-transactions"
        pinned_tx = pinned_routing / "geoip-transactions-pinned"
        tx_dir.rename(pinned_tx)
        tx_dir.symlink_to(outside, target_is_directory=True)
        lock_fd = fs.create_exclusive("geoip-transactions", "geoip-cache.lock")
        try:
            os.write(lock_fd, b"lock")
            os.fsync(lock_fd)
        finally:
            os.close(lock_fd)
        assert (pinned_tx / "geoip-cache.lock").read_bytes() == b"lock"
        assert not (outside / "geoip-cache.lock").exists()

        fs.replace("cache", "dirfd-transaction-probe", "cache", "published.dat")
        assert (pinned_cache / "published.dat").read_bytes() == b"transaction-context"
        fs.unlink("cache", "published.dat")
        fs.fsync_directory("cache")

        held_fd = fs.directory_fd("sources")
    try:
        os.fstat(held_fd)
    except OSError:
        pass
    else:
        raise AssertionError("GeoIP transaction filesystem context leaked a directory FD")
    try:
        fs.directory_fd("cache")
    except GeoIPFilesystemError:
        pass
    else:
        raise AssertionError("Closed GeoIP transaction filesystem context remained usable")



# Platforms without the complete descriptor-relative primitive set fail closed.
with tempfile.TemporaryDirectory(prefix="geoip-no-dirfd-") as temp:
    with patch.object(geoip_fs_module, "_DIRFD_SUPPORTED", False):
        try:
            open_directory(Path(temp), private=True)
        except GeoIPFilesystemError as exc:
            assert "lacks required" in str(exc)
        else:
            raise AssertionError("GeoIP dirfd traversal did not fail closed without required primitives")

# Descriptor-relative resource names reject both POSIX and Windows separators.
for unsafe_name in ("nested/file", r"nested\file", ".", "..", ""):
    try:
        GeoIPTransactionFS._basename(unsafe_name)
    except GeoIPFilesystemError:
        pass
    else:
        raise AssertionError(f"GeoIP transaction accepted a non-basename resource: {unsafe_name!r}")

# Bounded reads and exclusive writes stay relative to pinned directory FDs.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-io-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        fs.write_exclusive("cache", "bounded.bin", b"descriptor-data")
        assert fs.read_regular(
            "cache", "bounded.bin", limit=32, label="test resource",
            require_private=True,
        ) == b"descriptor-data"
        assert fs.read_regular(
            "cache", "missing.bin", limit=32, label="missing resource",
        ) is None
        try:
            fs.read_regular("cache", "bounded.bin", limit=4, label="oversized resource")
        except GeoIPFilesystemError as exc:
            assert "bounded regular file" in str(exc) or "size limit" in str(exc)
        else:
            raise AssertionError("GeoIP descriptor read accepted a file above its size limit")
        try:
            fs.write_exclusive("cache", "bounded.bin", b"must-not-overwrite")
        except FileExistsError:
            pass
        else:
            raise AssertionError("GeoIP exclusive writer overwrote an existing resource")
        assert fs.read_regular(
            "cache", "bounded.bin", limit=32, label="test resource",
        ) == b"descriptor-data"


# Descriptor-relative stat is no-follow, and rename publication replaces the
# directory entry itself (including a symlink) rather than its referent.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-rename-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    outside = root / "outside.bin"
    outside.write_bytes(b"outside-must-remain-unchanged")
    with GeoIPTransactionFS(state) as fs:
        fs.write_exclusive("cache", "candidate", b"published-candidate")
        (state / "routing" / "cache" / "destination").symlink_to(outside)
        info = fs.stat("cache", "destination")
        assert stat.S_ISLNK(info.st_mode), "descriptor stat unexpectedly followed a symlink"
        fs.replace("cache", "candidate", "cache", "destination")
        published = fs.read_regular(
            "cache", "destination", limit=64, label="published destination",
        )
        assert published == b"published-candidate"
        assert outside.read_bytes() == b"outside-must-remain-unchanged"
        try:
            fs.read_regular("cache", "candidate", limit=64, label="consumed stage")
        except GeoIPFilesystemError:
            pass
        else:
            assert fs.read_regular(
                "cache", "candidate", limit=64, label="consumed stage",
            ) is None

# File fsync is performed on a no-follow descriptor opened relative to the pinned directory.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-fsync-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    outside = root / "outside-fsync"
    outside.write_bytes(b"must-not-be-opened-through-symlink")
    with GeoIPTransactionFS(state) as fs:
        fs.write_exclusive("cache", "durable.bin", b"durable")
        fs.fsync_file("cache", "durable.bin")
        (state / "routing" / "cache" / "linked.bin").symlink_to(outside)
        try:
            fs.fsync_file("cache", "linked.bin")
        except OSError:
            pass
        else:
            raise AssertionError("GeoIP file fsync followed a symlink")

# Nonblocking descriptor opens reject FIFOs without hanging the transaction.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-fifo-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        fifo_path = state / "routing" / "cache" / "blocked.fifo"
        os.mkfifo(fifo_path, 0o600)
        for operation in (
            lambda: fs.read_regular("cache", "blocked.fifo", limit=64, label="FIFO probe"),
            lambda: fs.fsync_file("cache", "blocked.fifo"),
        ):
            try:
                operation()
            except GeoIPFilesystemError:
                pass
            else:
                raise AssertionError("GeoIP descriptor operation accepted a FIFO")

# Transaction locks are opened, validated and flocked relative to the pinned tx directory.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-lock-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        lock_fd = fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
        try:
            lock_info = os.fstat(lock_fd)
            assert stat.S_ISREG(lock_info.st_mode)
            assert lock_info.st_uid == os.geteuid()
            assert lock_info.st_nlink == 1
            assert lock_info.st_mode & 0o077 == 0
            contender_fd = fs.open_file(
                "geoip-transactions", "geoip-cache.lock", os.O_RDWR,
            )
            try:
                try:
                    fcntl.flock(contender_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise AssertionError("GeoIP transaction lock did not exclude a second opener")
            finally:
                os.close(contender_fd)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

    with GeoIPTransactionFS(state) as fs:
        lock_path = state / "routing" / "geoip-transactions" / "geoip-cache.lock"
        lock_path.unlink()
        outside_lock = Path(temp) / "outside-lock"
        outside_lock.write_text("outside", encoding="utf-8")
        lock_path.symlink_to(outside_lock)
        try:
            fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
        except OSError:
            pass
        else:
            raise AssertionError("GeoIP transaction lock followed a symlink")
        lock_path.unlink()
        lock_path.write_text("linked", encoding="utf-8")
        os.chmod(lock_path, 0o600)
        os.link(lock_path, Path(temp) / "lock-hardlink")
        try:
            fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
        except GeoIPFilesystemError:
            pass
        else:
            raise AssertionError("GeoIP transaction lock accepted a hard-link alias")


# The transaction lock remains anchored to the pinned directory even if its
# pathname is replaced after the filesystem context has been opened.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-lock-pinned-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    outside = root / "outside"
    outside.mkdir(mode=0o700)
    os.chmod(outside, 0o700)
    with GeoIPTransactionFS(state) as fs:
        tx_path = state / "routing" / "geoip-transactions"
        pinned_tx = state / "routing" / "geoip-transactions-pinned"
        tx_path.rename(pinned_tx)
        tx_path.symlink_to(outside, target_is_directory=True)

        lock_fd = fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
        try:
            lock_info = os.fstat(lock_fd)
            assert stat.S_ISREG(lock_info.st_mode)
            assert lock_info.st_nlink == 1
            assert lock_info.st_uid == os.geteuid()
            assert lock_info.st_mode & 0o077 == 0
            assert (pinned_tx / "geoip-cache.lock").exists()
            assert not (outside / "geoip-cache.lock").exists()

            contender_fd = fs.open_file(
                "geoip-transactions", "geoip-cache.lock", os.O_RDWR,
            )
            try:
                try:
                    fcntl.flock(contender_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise AssertionError(
                        "Pinned GeoIP lock did not exclude a second opener after pathname replacement"
                    )
            finally:
                os.close(contender_fd)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

# A FIFO at the lock name must be rejected without blocking the caller.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-lock-fifo-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        fifo_path = state / "routing" / "geoip-transactions" / "geoip-cache.lock"
        os.mkfifo(fifo_path, 0o600)
        try:
            fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
        except GeoIPFilesystemError:
            pass
        else:
            raise AssertionError("GeoIP transaction lock accepted a FIFO")



# Descriptor-relative stage and journal publication use only pinned directory FDs.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-journal-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "a" * 32
    document = {
        "schema_version": 1,
        "kind": "server-deployment-geoip-cache-transaction",
        "operation_id": operation_id,
        "phase": "PREPARED",
    }
    with GeoIPTransactionFS(state) as fs:
        stage_name = _tx_write_stage(
            fs, "cache", "geoip.dat", b"candidate",
            operation_id, "stage",
        )
        assert stage_name.startswith(f".geoip.dat.{operation_id}.stage.")
        assert fs.read_regular(
            "cache", stage_name, limit=64, label="descriptor stage",
            require_private=True,
        ) == b"candidate"
        _tx_write_journal(fs, document)
        expected = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=64 * 1024, label="descriptor journal", require_private=True,
        ) == expected
        # The production journal reader can consume the same pinned directory FD.
        from routing.geoip_cache import _journal_read
        full_document = {
            "schema_version": 1,
            "kind": "server-deployment-geoip-cache-transaction",
            "operation_id": operation_id,
            "phase": "PREPARED",
            "config_path": str(state / "routing" / "sources" / "geoip-provider.yaml"),
            "artifact_path": str(state / "routing" / "cache" / "geoip.dat"),
            "config": {"before_sha256": "absent", "after_sha256": "0" * 64, "backup_name": None, "stage_name": ".geoip-provider.yaml." + operation_id + ".stage.12345678"},
            "artifact": {"before_sha256": "absent", "after_sha256": "1" * 64, "backup_name": None, "stage_name": ".geoip.dat." + operation_id + ".stage.12345678"},
        }
        _tx_write_journal(fs, full_document)
        journal_path = state / "routing" / "geoip-transactions" / "geoip-cache.transaction.json"
        assert _journal_read(journal_path, Path(full_document["config_path"]), Path(full_document["artifact_path"]), fs=fs) == full_document
        journal_path = state / "routing" / "geoip-transactions" / "geoip-cache.transaction.json"
        assert journal_path.stat().st_mode & 0o777 == 0o600

        previous = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=64 * 1024, label="existing descriptor journal",
        )
        with patch.object(fs, "replace", side_effect=OSError("injected rename failure")):
            try:
                _tx_write_journal(fs, dict(document, phase="APPLYING"))
            except OSError:
                pass
            else:
                raise AssertionError("descriptor journal writer ignored an injected rename failure")
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=64 * 1024, label="preserved descriptor journal",
        ) == previous
        # A stage proven not to have been renamed is removed immediately.
        names = fs.list_names("geoip-transactions")
        assert not any(name.startswith(f".geoip-cache.transaction.json.{operation_id}.journal.") for name in names)

print("GeoIP descriptor-relative filesystem traversal tests passed.")




# Journal publication can succeed before replace reports an uncertain failure.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-journal-publish-uncertain-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "d" * 32
    prepared = {
        "schema_version": 1, "kind": "server-deployment-geoip-cache-transaction",
        "operation_id": operation_id, "phase": "PREPARED",
    }
    applying = dict(prepared, phase="APPLYING")
    with GeoIPTransactionFS(state) as fs:
        _tx_write_journal(fs, prepared)
        original_replace = fs.replace
        injected = [False]

        def replace_then_raise(
            source_directory: str, source_name: str,
            target_directory: str, target_name: str,
        ) -> None:
            original_replace(source_directory, source_name, target_directory, target_name)
            if target_name == "geoip-cache.transaction.json" and not injected[0]:
                injected[0] = True
                raise OSError("injected post-publication journal replace uncertainty")

        with patch.object(fs, "replace", side_effect=replace_then_raise):
            try:
                _tx_write_journal(fs, applying)
            except OSError:
                pass
            else:
                raise AssertionError("journal writer ignored post-publication replace failure")

        assert injected[0]
        published = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after uncertain replace",
        )
        assert json.loads(published)["phase"] == "APPLYING"
        # Publication has happened, so the stage name must no longer exist.
        assert not any(
            name.startswith(f".geoip-cache.transaction.json.{operation_id}.journal.")
            for name in fs.list_names("geoip-transactions")
        )


# A journal file-fsync failure after rename leaves the new journal visible and intact.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-journal-fsync-uncertain-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "e" * 32
    prepared = {
        "schema_version": 1, "kind": "server-deployment-geoip-cache-transaction",
        "operation_id": operation_id, "phase": "PREPARED",
    }
    applying = dict(prepared, phase="APPLYING")
    with GeoIPTransactionFS(state) as fs:
        _tx_write_journal(fs, prepared)
        original_fsync_file = fs.fsync_file
        injected = [False]

        def fail_journal_fsync(directory: str, name: str) -> None:
            if directory == "geoip-transactions" and name == "geoip-cache.transaction.json" and not injected[0]:
                injected[0] = True
                raise OSError("injected post-rename journal file fsync failure")
            original_fsync_file(directory, name)

        with patch.object(fs, "fsync_file", side_effect=fail_journal_fsync):
            try:
                _tx_write_journal(fs, applying)
            except OSError:
                pass
            else:
                raise AssertionError("journal writer ignored post-rename file-fsync failure")
        assert injected[0]
        published = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after file-fsync uncertainty",
        )
        assert json.loads(published)["phase"] == "APPLYING"


# Cleanup unlink followed by directory-fsync failure is idempotently retryable.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-cleanup-fsync-uncertain-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "f" * 32
    resource_name = f".geoip.dat.{operation_id}.backup"
    with GeoIPTransactionFS(state) as fs:
        fd = fs.create_exclusive("cache", resource_name)
        try:
            os.write(fd, b"cleanup material")
            os.fsync(fd)
        finally:
            os.close(fd)
        original_fsync_directory = fs.fsync_directory
        injected = [False]

        def fail_cleanup_dir_fsync(directory: str) -> None:
            if directory == "cache" and not injected[0]:
                injected[0] = True
                raise OSError("injected cleanup directory-fsync failure")
            original_fsync_directory(directory)

        with patch.object(fs, "fsync_directory", side_effect=fail_cleanup_dir_fsync):
            try:
                _tx_cleanup_resource(fs, "cache", "geoip.dat", resource_name)
            except OSError:
                pass
            else:
                raise AssertionError("cleanup ignored post-unlink directory-fsync failure")
        assert injected[0]
        assert fs.read_regular(
            "cache", resource_name, limit=1024, label="unlinked cleanup resource",
        ) is None
        # The retry sees the resource already absent and safely returns False.
        assert _tx_cleanup_resource(fs, "cache", "geoip.dat", resource_name) is False


# Descriptor-relative backup publication and restore stay on the pinned target directory.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-backup-restore-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    old_bytes = b"previous-geoip-content"
    operation_id = "b" * 32
    with GeoIPTransactionFS(state) as fs:
        target_dir = state / "routing" / "cache"
        target_dir.rename(state / "routing" / "cache-pinned")
        (state / "routing" / "cache").symlink_to(root, target_is_directory=True)

        backup_name = _tx_write_backup(
            fs, "cache", "geoip.dat", old_bytes, operation_id,
            expected_digest=hashlib.sha256(old_bytes).hexdigest(),
        )
        assert backup_name == f".geoip.dat.{operation_id}.backup"
        assert (state / "routing" / "cache-pinned" / backup_name).read_bytes() == old_bytes
        assert not (root / backup_name).exists()

        # Simulate a published candidate, then restore the verified backup.
        candidate_fd = fs.create_exclusive("cache", "geoip.dat")
        try:
            os.write(candidate_fd, b"candidate")
            os.fsync(candidate_fd)
        finally:
            os.close(candidate_fd)
        _tx_restore(
            fs, "cache", "geoip.dat",
            {"before_sha256": hashlib.sha256(old_bytes).hexdigest(), "backup_name": backup_name},
            limit=1024,
        )
        assert fs.read_regular(
            "cache", "geoip.dat", limit=1024, label="restored cache",
        ) == old_bytes
        assert fs.read_regular(
            "cache", backup_name, limit=1024, label="retained backup",
            require_private=True,
        ) == old_bytes

        try:
            _tx_write_backup(
                fs, "cache", "geoip.dat", old_bytes, operation_id,
                expected_digest=hashlib.sha256(old_bytes).hexdigest(),
            )
        except GeoIPRecoveryRequired:
            pass
        else:
            raise AssertionError("GeoIP backup writer replaced an existing deterministic backup")

# Backup restore rejects symlink and hard-link aliases instead of consuming them.
for alias_kind in ("symlink", "hardlink"):
    with tempfile.TemporaryDirectory(prefix=f"geoip-txfs-backup-{alias_kind}-") as temp:
        state = Path(temp) / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        with GeoIPTransactionFS(state) as fs:
            backup_name = ".geoip.dat." + "c" * 32 + ".backup"
            backup_path = state / "routing" / "cache" / backup_name
            outside = Path(temp) / "outside-backup"
            outside.write_bytes(b"trusted-looking-backup")
            os.chmod(outside, 0o600)
            if alias_kind == "symlink":
                backup_path.symlink_to(outside)
            else:
                backup_path.write_bytes(outside.read_bytes())
                os.chmod(backup_path, 0o600)
                os.link(backup_path, Path(temp) / "backup-hardlink-alias")
            try:
                _tx_restore(
                    fs, "cache", "geoip.dat",
                    {
                        "before_sha256": hashlib.sha256(b"trusted-looking-backup").hexdigest(),
                        "backup_name": backup_name,
                    },
                    limit=1024,
                )
            except (GeoIPFilesystemError, GeoIPRecoveryRequired, OSError):
                pass
            else:
                raise AssertionError(f"GeoIP restore accepted a {alias_kind} backup alias")

# Restoring a target that was absent before the transaction removes it via the pinned FD.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-restore-absent-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        target_fd = fs.create_exclusive("sources", "geoip-provider.yaml")
        try:
            os.write(target_fd, b"new config")
        finally:
            os.close(target_fd)
        _tx_restore(
            fs, "sources", "geoip-provider.yaml",
            {"before_sha256": "absent", "backup_name": None},
            limit=1024,
        )
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024, label="absent rollback target",
        ) is None



# Fault injection: a failed backup rename removes only its private temporary stage.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-backup-rename-fault-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        with patch.object(fs, "replace", side_effect=OSError("injected backup rename failure")):
            try:
                _tx_write_backup(
                    fs, "cache", "geoip.dat", b"old",
                    "d" * 32, expected_digest=hashlib.sha256(b"old").hexdigest(),
                )
            except OSError:
                pass
            else:
                raise AssertionError("GeoIP backup writer ignored an injected rename failure")
        names = fs.list_names("cache")
        assert not any(name.endswith(".backup") for name in names)
        assert not any(".stage." in name for name in names)

# Fault injection: failure after backup rename preserves the now-published backup.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-backup-fsync-fault-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        real_fsync_directory = fs.fsync_directory
        calls = [0]

        def fail_second_directory_fsync(directory: str) -> None:
            calls[0] += 1
            if calls[0] == 2:
                raise OSError("injected post-rename directory fsync failure")
            real_fsync_directory(directory)

        with patch.object(fs, "fsync_directory", side_effect=fail_second_directory_fsync):
            try:
                _tx_write_backup(
                    fs, "cache", "geoip.dat", b"old",
                    "e" * 32, expected_digest=hashlib.sha256(b"old").hexdigest(),
                )
            except OSError:
                pass
            else:
                raise AssertionError("GeoIP backup writer ignored an injected fsync failure")
        backup_name = f".geoip.dat.{'e' * 32}.backup"
        assert fs.read_regular(
            "cache", backup_name, limit=16, label="uncertain backup",
            require_private=True,
        ) == b"old"

# Fault injection: restore publication that succeeds before directory fsync failure
# leaves the restored target readable and does not delete the only backup.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-restore-fsync-fault-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        old = b"original"
        operation_id = "f" * 32
        backup_name = _tx_write_backup(
            fs, "cache", "geoip.dat", old, operation_id,
            expected_digest=hashlib.sha256(old).hexdigest(),
        )
        target_fd = fs.create_exclusive("cache", "geoip.dat")
        try:
            os.write(target_fd, b"candidate")
        finally:
            os.close(target_fd)
        real_fsync_directory = fs.fsync_directory
        calls = [0]

        def fail_second_restore_fsync(directory: str) -> None:
            calls[0] += 1
            if calls[0] == 2:
                raise OSError("injected restore directory fsync failure")
            real_fsync_directory(directory)

        with patch.object(fs, "fsync_directory", side_effect=fail_second_restore_fsync):
            try:
                _tx_restore(
                    fs, "cache", "geoip.dat",
                    {"before_sha256": hashlib.sha256(old).hexdigest(), "backup_name": backup_name},
                    limit=1024,
                )
            except OSError:
                pass
            else:
                raise AssertionError("GeoIP restore ignored an injected post-publication fsync failure")
        assert fs.read_regular(
            "cache", "geoip.dat", limit=1024, label="uncertain restored target",
        ) == old
        assert fs.read_regular(
            "cache", backup_name, limit=1024, label="retained restore backup",
            require_private=True,
        ) == old



# Descriptor-relative transaction cleanup is idempotent and refuses aliases.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-cleanup-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    with GeoIPTransactionFS(state) as fs:
        stage_name = _tx_write_stage(
            fs, "cache", "geoip.dat", b"staged",
            "9" * 32, "stage",
        )
        cache_dir = state / "routing" / "cache"
        cache_dir.rename(state / "routing" / "cache-pinned")
        (state / "routing" / "cache").symlink_to(root, target_is_directory=True)
        assert _tx_cleanup_resource(
            fs, "cache", "geoip.dat", stage_name,
        ) is True
        assert _tx_cleanup_resource(
            fs, "cache", "geoip.dat", stage_name,
        ) is False
        assert not (state / "routing" / "cache-pinned" / stage_name).exists()
        assert not (root / stage_name).exists()

for alias_kind in ("symlink", "hardlink"):
    with tempfile.TemporaryDirectory(prefix=f"geoip-txfs-cleanup-{alias_kind}-") as temp:
        state = Path(temp) / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        with GeoIPTransactionFS(state) as fs:
            resource_name = ".geoip.dat." + "8" * 32 + ".backup"
            resource = state / "routing" / "cache" / resource_name
            outside = Path(temp) / "outside-cleanup"
            outside.write_bytes(b"do-not-delete")
            os.chmod(outside, 0o600)
            if alias_kind == "symlink":
                resource.symlink_to(outside)
            else:
                resource.write_bytes(outside.read_bytes())
                os.chmod(resource, 0o600)
                os.link(resource, Path(temp) / "cleanup-hardlink-alias")
            try:
                _tx_cleanup_resource(
                    fs, "cache", "geoip.dat", resource_name,
                )
            except (GeoIPRecoveryRequired, OSError):
                pass
            else:
                raise AssertionError(f"GeoIP cleanup accepted a {alias_kind} resource")
            assert outside.read_bytes() == b"do-not-delete"



# Descriptor-relative target matching remains bound to the pinned directory.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-matches-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    original = b"pinned target bytes"
    with GeoIPTransactionFS(state) as fs:
        target_fd = fs.create_exclusive("cache", "geoip.dat")
        try:
            os.write(target_fd, original)
            os.fsync(target_fd)
        finally:
            os.close(target_fd)
        digest = hashlib.sha256(original).hexdigest()
        assert _tx_matches(fs, "cache", "geoip.dat", digest, limit=1024)
        assert not _tx_matches(fs, "cache", "geoip.dat", "0" * 64, limit=1024)
        assert _tx_matches(fs, "cache", "missing.dat", "absent", limit=1024)

        pinned_dir = state / "routing" / "cache"
        pinned_dir.rename(state / "routing" / "cache-pinned")
        outside = root / "outside"
        outside.mkdir()
        (state / "routing" / "cache").symlink_to(outside, target_is_directory=True)
        assert _tx_matches(fs, "cache", "geoip.dat", digest, limit=1024)
        assert not (outside / "geoip.dat").exists()

# Descriptor-relative target matching rejects symlink and special-file substitutions.
for target_kind in ("symlink", "fifo"):
    with tempfile.TemporaryDirectory(prefix=f"geoip-txfs-matches-{target_kind}-") as temp:
        root = Path(temp)
        state = root / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        outside = root / "outside-target"
        outside.write_bytes(b"outside")
        os.chmod(outside, 0o600)
        with GeoIPTransactionFS(state) as fs:
            target = state / "routing" / "cache" / "geoip.dat"
            if target_kind == "symlink":
                target.symlink_to(outside)
            else:
                os.mkfifo(target, 0o600)
            try:
                _tx_matches(
                    fs, "cache", "geoip.dat",
                    hashlib.sha256(b"outside").hexdigest(), limit=1024,
                )
            except GeoIPFilesystemError:
                pass
            else:
                raise AssertionError(f"GeoIP target matcher accepted a {target_kind}")
            assert outside.read_bytes() == b"outside"


# Descriptor-relative recovery handles PREPARED cleanup and APPLYING rollback.
def _tx_test_document(state: Path, operation_id: str, phase: str, config_entry: dict, artifact_entry: dict) -> dict:
    return {
        "schema_version": 1,
        "kind": "server-deployment-geoip-cache-transaction",
        "operation_id": operation_id,
        "phase": phase,
        "config_path": str(state / "routing" / "sources" / "geoip-provider.yaml"),
        "artifact_path": str(state / "routing" / "cache" / "geoip.dat"),
        "config": config_entry,
        "artifact": artifact_entry,
    }


with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-prepared-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "1" * 32
    with GeoIPTransactionFS(state) as fs:
        config_stage = _tx_write_stage(
            fs, "sources", "geoip-provider.yaml", b"new-config",
            operation_id, "stage",
        )
        artifact_stage = _tx_write_stage(
            fs, "cache", "geoip.dat", b"new-artifact",
            operation_id, "stage",
        )
        document = _tx_test_document(
            state, operation_id, "PREPARED",
            {"before_sha256": "absent", "after_sha256": hashlib.sha256(b"new-config").hexdigest(),
             "backup_name": None, "stage_name": config_stage},
            {"before_sha256": "absent", "after_sha256": hashlib.sha256(b"new-artifact").hexdigest(),
             "backup_name": None, "stage_name": artifact_stage},
        )
        _tx_write_journal(fs, document)
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="recovered journal",
        ) is None
        assert config_stage not in fs.list_names("sources")
        assert artifact_stage not in fs.list_names("cache")


with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-applying-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "2" * 32
    old_config, new_config = b"old-config", b"new-config"
    old_artifact, new_artifact = b"old-artifact", b"new-artifact"
    with GeoIPTransactionFS(state) as fs:
        entries = {}
        for key, directory, name, old, new in (
            ("config", "sources", "geoip-provider.yaml", old_config, new_config),
            ("artifact", "cache", "geoip.dat", old_artifact, new_artifact),
        ):
            target_fd = fs.create_exclusive(directory, name)
            try:
                os.write(target_fd, old)
                os.fsync(target_fd)
            finally:
                os.close(target_fd)
            backup_name = _tx_write_backup(
                fs, directory, name, old, operation_id,
                expected_digest=hashlib.sha256(old).hexdigest(),
            )
            candidate = _tx_write_stage(
                fs, directory, name, new, operation_id, "stage",
            )
            fs.replace(directory, candidate, directory, name)
            fs.fsync_file(directory, name)
            fs.fsync_directory(directory)
            entries[key] = {
                "before_sha256": hashlib.sha256(old).hexdigest(),
                "after_sha256": hashlib.sha256(new).hexdigest(),
                "backup_name": backup_name,
                "stage_name": None,
            }
        document = _tx_test_document(
            state, operation_id, "APPLYING", entries["config"], entries["artifact"],
        )
        _tx_write_journal(fs, document)
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024, label="restored config",
        ) == old_config
        assert fs.read_regular(
            "cache", "geoip.dat", limit=1024, label="restored artifact",
        ) == old_artifact
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="recovered journal",
        ) is None
        assert not any(name.endswith(".backup") for name in fs.list_names("sources"))
        assert not any(name.endswith(".backup") for name in fs.list_names("cache"))


# A COMMITTED journal with mismatched targets is preserved, never rolled back or cleaned.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-committed-mismatch-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "3" * 32
    with GeoIPTransactionFS(state) as fs:
        old_config = b"committed-old-config"
        backup_name = _tx_write_backup(
            fs, "sources", "geoip-provider.yaml", old_config, operation_id,
            expected_digest=hashlib.sha256(old_config).hexdigest(),
        )
        target_fd = fs.create_exclusive("sources", "geoip-provider.yaml")
        try:
            os.write(target_fd, b"unexpected")
        finally:
            os.close(target_fd)
        entry = {
            "before_sha256": hashlib.sha256(old_config).hexdigest(),
            "after_sha256": hashlib.sha256(b"expected").hexdigest(),
            "backup_name": backup_name,
            "stage_name": None,
        }
        absent = {
            "before_sha256": "absent", "after_sha256": "absent",
            "backup_name": None, "stage_name": None,
        }
        document = _tx_test_document(state, operation_id, "COMMITTED", entry, absent)
        _tx_write_journal(fs, document)
        try:
            _tx_recover_locked(
                fs, Path(document["config_path"]), Path(document["artifact_path"]),
            )
        except GeoIPRecoveryRequired:
            pass
        else:
            raise AssertionError("COMMITTED recovery accepted mismatched targets")
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="preserved journal",
        ) is not None
        assert fs.read_regular(
            "sources", backup_name, limit=1024,
            label="preserved rollback backup", require_private=True,
        ) == old_config





# Partial descriptor-relative rollback is recoverable after the second target fails.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-partial-rollback-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "5" * 32
    old_config, new_config = b"partial-old-config", b"partial-new-config"
    old_artifact, new_artifact = b"partial-old-artifact", b"partial-new-artifact"
    with GeoIPTransactionFS(state) as fs:
        entries = {}
        for key, directory, name, old, new in (
            ("config", "sources", "geoip-provider.yaml", old_config, new_config),
            ("artifact", "cache", "geoip.dat", old_artifact, new_artifact),
        ):
            target_fd = fs.create_exclusive(directory, name)
            try:
                os.write(target_fd, old)
                os.fsync(target_fd)
            finally:
                os.close(target_fd)
            backup_name = _tx_write_backup(
                fs, directory, name, old, operation_id,
                expected_digest=hashlib.sha256(old).hexdigest(),
            )
            stage_name = _tx_write_stage(fs, directory, name, new, operation_id, "stage")
            fs.replace(directory, stage_name, directory, name)
            fs.fsync_file(directory, name)
            fs.fsync_directory(directory)
            entries[key] = {
                "before_sha256": hashlib.sha256(old).hexdigest(),
                "after_sha256": hashlib.sha256(new).hexdigest(),
                "backup_name": backup_name,
                "stage_name": None,
            }
        document = _tx_test_document(
            state, operation_id, "APPLYING", entries["config"], entries["artifact"],
        )
        _tx_write_journal(fs, document)
        original_replace = fs.replace
        injected = [False]

        def fail_second_restore(
            source_directory: str, source_name: str,
            destination_directory: str, destination_name: str,
        ) -> None:
            if (
                source_directory == "cache"
                and destination_directory == "cache"
                and source_name.endswith(".restore." + source_name.rsplit(".", 1)[-1])
                and not injected[0]
            ):
                injected[0] = True
                raise OSError("injected second-target restore publication failure")
            original_replace(
                source_directory, source_name, destination_directory, destination_name,
            )

        with patch.object(fs, "replace", side_effect=fail_second_restore):
            try:
                _tx_recover_locked(
                    fs, Path(document["config_path"]), Path(document["artifact_path"]),
                )
            except GeoIPRecoveryRequired:
                pass
            else:
                raise AssertionError("partial rollback failure was not surfaced")

        assert injected[0], "second-target restore fault was not reached"
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024, label="partially restored config",
        ) == old_config
        assert fs.read_regular(
            "cache", "geoip.dat", limit=1024, label="not-yet-restored artifact",
        ) == new_artifact
        journal_raw = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="partial rollback journal",
        )
        assert json.loads(journal_raw)["phase"] == "RECOVERY_REQUIRED"
        for directory, name in (
            ("sources", entries["config"]["backup_name"]),
            ("cache", entries["artifact"]["backup_name"]),
        ):
            assert fs.read_regular(
                directory, name, limit=1024, label="retained partial rollback backup",
                require_private=True,
            ) is not None

        # A retry starts from the durable recovery-required journal and restores
        # both targets, including the target already restored by the first attempt.
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024, label="retried config",
        ) == old_config
        assert fs.read_regular(
            "cache", "geoip.dat", limit=1024, label="retried artifact",
        ) == old_artifact
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after partial rollback retry",
        ) is None




# Full recovery keeps the terminal journal when backup unlink succeeds but dir fsync fails.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-cleanup-fsync-retry-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "7" * 32
    old_config = b"durably-restored-config"
    with GeoIPTransactionFS(state) as fs:
        backup_name = _tx_write_backup(
            fs, "sources", "geoip-provider.yaml", old_config, operation_id,
            expected_digest=hashlib.sha256(old_config).hexdigest(),
        )
        target_fd = fs.create_exclusive("sources", "geoip-provider.yaml")
        try:
            os.write(target_fd, old_config)
            os.fsync(target_fd)
        finally:
            os.close(target_fd)
        config_entry = {
            "before_sha256": hashlib.sha256(old_config).hexdigest(),
            "after_sha256": hashlib.sha256(b"new-config").hexdigest(),
            "backup_name": backup_name,
            "stage_name": None,
        }
        absent = {
            "before_sha256": "absent", "after_sha256": "absent",
            "backup_name": None, "stage_name": None,
        }
        document = _tx_test_document(
            state, operation_id, "ROLLED_BACK", config_entry, absent,
        )
        _tx_write_journal(fs, document)
        original_fsync_directory = fs.fsync_directory
        injected = [False]

        def fail_after_backup_unlink(directory: str) -> None:
            original_fsync_directory(directory)
            if directory == "sources" and not injected[0]:
                injected[0] = True
                raise OSError("injected post-unlink backup directory-fsync uncertainty")

        with patch.object(fs, "fsync_directory", side_effect=fail_after_backup_unlink):
            try:
                _tx_recover_locked(
                    fs, Path(document["config_path"]), Path(document["artifact_path"]),
                )
            except GeoIPRecoveryRequired:
                pass
            else:
                raise AssertionError("recovery ignored post-unlink cleanup fsync failure")

        assert injected[0]
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024, label="terminal restored config",
        ) == old_config
        assert fs.read_regular(
            "sources", backup_name, limit=1024, label="backup after unlink",
        ) is None
        journal_raw = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="terminal journal after cleanup fsync failure",
        )
        assert json.loads(journal_raw)["phase"] == "ROLLED_BACK"

        # Since the backup unlink may already have reached disk, retry must only
        # verify the terminal pair and finish idempotent cleanup.
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after cleanup fsync retry",
        ) is None


# Terminal cleanup is retryable and must not downgrade ROLLED_BACK after partial cleanup.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-recover-cleanup-retry-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "4" * 32
    old_config = b"restored-config"
    with GeoIPTransactionFS(state) as fs:
        backup_name = _tx_write_backup(
            fs, "sources", "geoip-provider.yaml", old_config, operation_id,
            expected_digest=hashlib.sha256(old_config).hexdigest(),
        )
        target_fd = fs.create_exclusive("sources", "geoip-provider.yaml")
        try:
            os.write(target_fd, old_config)
        finally:
            os.close(target_fd)
        config_entry = {
            "before_sha256": hashlib.sha256(old_config).hexdigest(),
            "after_sha256": hashlib.sha256(b"candidate").hexdigest(),
            "backup_name": backup_name,
            "stage_name": None,
        }
        absent = {
            "before_sha256": "absent", "after_sha256": "absent",
            "backup_name": None, "stage_name": None,
        }
        document = _tx_test_document(
            state, operation_id, "ROLLED_BACK", config_entry, absent,
        )
        _tx_write_journal(fs, document)
        original_unlink = fs.unlink

        def fail_backup_unlink(directory: str, name: str, *, missing_ok: bool = False) -> None:
            if directory == "sources" and name == backup_name:
                raise OSError("injected cleanup unlink failure")
            original_unlink(directory, name, missing_ok=missing_ok)

        with patch.object(fs, "unlink", side_effect=fail_backup_unlink):
            try:
                _tx_recover_locked(
                    fs, Path(document["config_path"]), Path(document["artifact_path"]),
                )
            except GeoIPRecoveryRequired:
                pass
            else:
                raise AssertionError("recovery ignored a cleanup unlink failure")
        preserved = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="preserved terminal journal",
        )
        assert json.loads(preserved)["phase"] == "ROLLED_BACK"
        assert fs.read_regular(
            "sources", backup_name, limit=1024,
            label="backup retained after cleanup failure", require_private=True,
        ) == old_config
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="cleaned terminal journal",
        ) is None



# Cleanup boundary: stage and restore unlinks remain idempotent when directory fsync fails.
for cleanup_kind in ("stage", "restore"):
    with tempfile.TemporaryDirectory(prefix=f"geoip-txfs-{cleanup_kind}-cleanup-fsync-") as temp:
        state = Path(temp) / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        operation_id = "a" * 32
        with GeoIPTransactionFS(state) as fs:
            resource_name = _tx_write_stage(
                fs, "cache", "geoip.dat", b"temporary",
                operation_id, cleanup_kind,
            )
            real_fsync_directory = fs.fsync_directory
            calls = [0]

            def fail_cleanup_fsync(directory: str) -> None:
                calls[0] += 1
                if directory == "cache" and calls[0] == 1:
                    real_fsync_directory(directory)
                    raise OSError("injected post-unlink stage/restore directory-fsync failure")
                real_fsync_directory(directory)

            with patch.object(fs, "fsync_directory", side_effect=fail_cleanup_fsync):
                try:
                    _tx_cleanup_resource(
                        fs, "cache", "geoip.dat", resource_name,
                        kinds=(cleanup_kind,),
                    )
                except OSError:
                    pass
                else:
                    raise AssertionError(f"{cleanup_kind} cleanup fsync failure was not surfaced")

            assert fs.read_regular(
                "cache", resource_name, limit=1024, label=f"unlinked {cleanup_kind}",
            ) is None
            assert _tx_cleanup_resource(
                fs, "cache", "geoip.dat", resource_name,
                kinds=(cleanup_kind,),
            ) is False


# Full cleanup retries across both target directories after cache unlink/fsync uncertainty.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-cleanup-cache-fsync-retry-") as temp:
    root = Path(temp)
    state = root / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "b" * 32
    config_raw = b"terminal-config"
    artifact_raw = b"terminal-artifact"
    with GeoIPTransactionFS(state) as fs:
        entries = {}
        for key, directory, name, raw in (
            ("config", "sources", "geoip-provider.yaml", config_raw),
            ("artifact", "cache", "geoip.dat", artifact_raw),
        ):
            backup_name = _tx_write_backup(
                fs, directory, name, raw, operation_id,
                expected_digest=hashlib.sha256(raw).hexdigest(),
            )
            target_fd = fs.create_exclusive(directory, name)
            try:
                os.write(target_fd, raw)
                os.fsync(target_fd)
            finally:
                os.close(target_fd)
            entries[key] = {
                "before_sha256": hashlib.sha256(raw).hexdigest(),
                "after_sha256": hashlib.sha256(b"candidate-" + key.encode()).hexdigest(),
                "backup_name": backup_name,
                "stage_name": None,
            }
        document = _tx_test_document(
            state, operation_id, "ROLLED_BACK", entries["config"], entries["artifact"],
        )
        _tx_write_journal(fs, document)
        original_fsync_directory = fs.fsync_directory
        injected = [False]

        def fail_cache_cleanup_fsync(directory: str) -> None:
            original_fsync_directory(directory)
            if directory == "cache" and not injected[0]:
                injected[0] = True
                raise OSError("injected cache backup cleanup fsync uncertainty")

        with patch.object(fs, "fsync_directory", side_effect=fail_cache_cleanup_fsync):
            try:
                _tx_recover_locked(
                    fs, Path(document["config_path"]), Path(document["artifact_path"]),
                )
            except GeoIPRecoveryRequired:
                pass
            else:
                raise AssertionError("cache cleanup fsync failure was not surfaced")

        assert injected[0]
        assert fs.read_regular(
            "sources", entries["config"]["backup_name"], limit=1024,
            label="config backup after first cleanup pass",
        ) is None
        assert fs.read_regular(
            "cache", entries["artifact"]["backup_name"], limit=1024,
            label="artifact backup after uncertain unlink",
        ) is None
        journal_raw = fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after cross-directory cleanup failure",
        )
        assert json.loads(journal_raw)["phase"] == "ROLLED_BACK"

        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after cross-directory cleanup retry",
        ) is None


# Journal unlink is deliberately last: a post-unlink fsync error may report uncertainty,
# but all transaction resources have already been removed and the missing journal is terminal.
with tempfile.TemporaryDirectory(prefix="geoip-txfs-journal-unlink-fsync-") as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    os.chmod(state, 0o700)
    operation_id = "c" * 32
    raw = b"terminal-config"
    with GeoIPTransactionFS(state) as fs:
        target_fd = fs.create_exclusive("sources", "geoip-provider.yaml")
        try:
            os.write(target_fd, raw)
            os.fsync(target_fd)
        finally:
            os.close(target_fd)
        backup_name = _tx_write_backup(
            fs, "sources", "geoip-provider.yaml", raw, operation_id,
            expected_digest=hashlib.sha256(raw).hexdigest(),
        )
        absent = {
            "before_sha256": "absent", "after_sha256": "absent",
            "backup_name": None, "stage_name": None,
        }
        config_entry = {
            "before_sha256": hashlib.sha256(raw).hexdigest(),
            "after_sha256": hashlib.sha256(b"candidate").hexdigest(),
            "backup_name": backup_name, "stage_name": None,
        }
        document = _tx_test_document(
            state, operation_id, "ROLLED_BACK", config_entry, absent,
        )
        _tx_write_journal(fs, document)
        original_fsync_directory = fs.fsync_directory
        injected = [False]

        def fail_journal_unlink_fsync(directory: str) -> None:
            original_fsync_directory(directory)
            if directory == "geoip-transactions" and not injected[0]:
                injected[0] = True
                raise OSError("injected post-journal-unlink directory-fsync uncertainty")

        with patch.object(fs, "fsync_directory", side_effect=fail_journal_unlink_fsync):
            try:
                _tx_recover_locked(
                    fs, Path(document["config_path"]), Path(document["artifact_path"]),
                )
            except GeoIPRecoveryRequired:
                pass
            else:
                raise AssertionError("journal unlink fsync failure was not surfaced")

        assert injected[0]
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after final unlink",
        ) is None
        assert fs.read_regular(
            "sources", "geoip-provider.yaml", limit=1024,
            label="terminal target after journal removal",
        ) == raw

        # No journal means cleanup had already crossed its final boundary; retry is a no-op.
        _tx_recover_locked(
            fs, Path(document["config_path"]), Path(document["artifact_path"]),
        )
        assert fs.read_regular(
            "geoip-transactions", "geoip-cache.transaction.json",
            limit=65536, label="journal after no-op retry",
        ) is None


# Recovery decisions after uncertain PREPARED/APPLYING journal publication.
# The rename is performed before the injected error, so recovery must trust the
# journal visible through the same pinned directory and reconcile its phase.
for uncertain_phase in ("PREPARED", "APPLYING"):
    with tempfile.TemporaryDirectory(prefix=f"geoip-txfs-recover-uncertain-{uncertain_phase.lower()}-") as temp:
        root = Path(temp)
        state = root / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        operation_id = "d" * 32 if uncertain_phase == "PREPARED" else "e" * 32
        originals = {
            "config": b"original-provider-config",
            "artifact": b"original-geoip-cache",
        }
        candidates = {
            "config": b"candidate-provider-config",
            "artifact": b"candidate-geoip-cache",
        }
        locations = {
            "config": ("sources", "geoip-provider.yaml"),
            "artifact": ("cache", "geoip.dat"),
        }

        with GeoIPTransactionFS(state) as fs:
            entries = {}
            for key in ("config", "artifact"):
                directory, target_name = locations[key]
                old = originals[key]
                new = candidates[key]
                target_fd = fs.create_exclusive(directory, target_name)
                try:
                    os.write(target_fd, old)
                    os.fsync(target_fd)
                finally:
                    os.close(target_fd)
                backup_name = _tx_write_backup(
                    fs, directory, target_name, old, operation_id,
                    expected_digest=hashlib.sha256(old).hexdigest(),
                )
                stage_name = _tx_write_stage(
                    fs, directory, target_name, new, operation_id, "stage",
                )
                entries[key] = {
                    "before_sha256": hashlib.sha256(old).hexdigest(),
                    "after_sha256": hashlib.sha256(new).hexdigest(),
                    "backup_name": backup_name,
                    "stage_name": stage_name,
                }

            document = _tx_test_document(
                state, operation_id, uncertain_phase,
                entries["config"], entries["artifact"],
            )
            if uncertain_phase == "APPLYING":
                for key in ("config", "artifact"):
                    directory, target_name = locations[key]
                    fs.replace(directory, entries[key]["stage_name"], directory, target_name)
                    fs.fsync_file(directory, target_name)
                    fs.fsync_directory(directory)

            original_replace = fs.replace
            injected = [False]

            def publish_then_report_failure(
                source_directory: str, source_name: str,
                destination_directory: str, destination_name: str,
            ) -> None:
                original_replace(
                    source_directory, source_name, destination_directory, destination_name,
                )
                if (
                    destination_directory == "geoip-transactions"
                    and destination_name == "geoip-cache.transaction.json"
                    and not injected[0]
                ):
                    injected[0] = True
                    raise OSError(f"injected uncertain {uncertain_phase} journal publication")

            with patch.object(fs, "replace", side_effect=publish_then_report_failure):
                try:
                    _tx_write_journal(fs, document)
                except OSError:
                    pass
                else:
                    raise AssertionError(
                        f"{uncertain_phase} journal publication uncertainty was not surfaced"
                    )

            assert injected[0]
            visible = fs.read_regular(
                "geoip-transactions", "geoip-cache.transaction.json",
                limit=65536, label=f"visible uncertain {uncertain_phase} journal",
            )
            assert json.loads(visible)["phase"] == uncertain_phase

            # PREPARED leaves both targets untouched and only discards staged
            # resources. APPLYING restores both original targets from backups.
            _tx_recover_locked(
                fs, Path(document["config_path"]), Path(document["artifact_path"]),
            )
            for key in ("config", "artifact"):
                directory, target_name = locations[key]
                assert fs.read_regular(
                    directory, target_name, limit=1024,
                    label=f"{uncertain_phase} recovery {key}",
                ) == originals[key]
            assert fs.read_regular(
                "geoip-transactions", "geoip-cache.transaction.json",
                limit=65536, label=f"journal after {uncertain_phase} recovery",
            ) is None


# Full recovery after journal file-fsync and transaction-directory fsync uncertainty.
# Each failure is injected after the new phase has been renamed into place, then
# recovery is run with a fresh, unpatched filesystem context as after process restart.
for uncertain_phase in ("PREPARED", "APPLYING"):
    for failure_kind in ("file_fsync", "directory_fsync"):
        with tempfile.TemporaryDirectory(
            prefix=f"geoip-txfs-recover-{uncertain_phase.lower()}-{failure_kind}-",
        ) as temp:
            root = Path(temp)
            state = root / "state"
            state.mkdir(mode=0o700)
            os.chmod(state, 0o700)
            operation_id = (
                ("1" if uncertain_phase == "PREPARED" else "2")
                + ("a" if failure_kind == "file_fsync" else "b") * 31
            )
            originals = {
                "config": b"fsync-original-provider-config",
                "artifact": b"fsync-original-geoip-cache",
            }
            candidates = {
                "config": b"fsync-candidate-provider-config",
                "artifact": b"fsync-candidate-geoip-cache",
            }
            locations = {
                "config": ("sources", "geoip-provider.yaml"),
                "artifact": ("cache", "geoip.dat"),
            }

            with GeoIPTransactionFS(state) as fs:
                entries = {}
                for key in ("config", "artifact"):
                    directory, target_name = locations[key]
                    old = originals[key]
                    new = candidates[key]
                    target_fd = fs.create_exclusive(directory, target_name)
                    try:
                        os.write(target_fd, old)
                        os.fsync(target_fd)
                    finally:
                        os.close(target_fd)
                    backup_name = _tx_write_backup(
                        fs, directory, target_name, old, operation_id,
                        expected_digest=hashlib.sha256(old).hexdigest(),
                    )
                    stage_name = _tx_write_stage(
                        fs, directory, target_name, new, operation_id, "stage",
                    )
                    entries[key] = {
                        "before_sha256": hashlib.sha256(old).hexdigest(),
                        "after_sha256": hashlib.sha256(new).hexdigest(),
                        "backup_name": backup_name,
                        "stage_name": stage_name,
                    }

                document = _tx_test_document(
                    state, operation_id, uncertain_phase,
                    entries["config"], entries["artifact"],
                )
                if uncertain_phase == "APPLYING":
                    for key in ("config", "artifact"):
                        directory, target_name = locations[key]
                        fs.replace(
                            directory, entries[key]["stage_name"],
                            directory, target_name,
                        )
                        fs.fsync_file(directory, target_name)
                        fs.fsync_directory(directory)

                injected = [False]
                if failure_kind == "file_fsync":
                    original_fsync = fs.fsync_file

                    def fail_after_journal_rename(directory: str, name: str) -> None:
                        if (
                            directory == "geoip-transactions"
                            and name == "geoip-cache.transaction.json"
                            and not injected[0]
                        ):
                            injected[0] = True
                            raise OSError("injected post-rename journal file-fsync uncertainty")
                        original_fsync(directory, name)

                    patcher = patch.object(fs, "fsync_file", side_effect=fail_after_journal_rename)
                else:
                    original_fsync_directory = fs.fsync_directory
                    tx_directory_calls = [0]

                    def fail_after_journal_rename_directory_fsync(directory: str) -> None:
                        if directory == "geoip-transactions":
                            tx_directory_calls[0] += 1
                            # First call makes the journal stage durable. The second
                            # follows rename and is the journal publication barrier.
                            if tx_directory_calls[0] == 2 and not injected[0]:
                                original_fsync_directory(directory)
                                injected[0] = True
                                raise OSError("injected post-rename journal directory-fsync uncertainty")
                        original_fsync_directory(directory)

                    patcher = patch.object(
                        fs, "fsync_directory",
                        side_effect=fail_after_journal_rename_directory_fsync,
                    )

                with patcher:
                    try:
                        _tx_write_journal(fs, document)
                    except OSError:
                        pass
                    else:
                        raise AssertionError(
                            f"{uncertain_phase}/{failure_kind} journal fsync uncertainty was not surfaced"
                        )

                assert injected[0], f"{uncertain_phase}/{failure_kind} fault was not reached"
                visible = fs.read_regular(
                    "geoip-transactions", "geoip-cache.transaction.json",
                    limit=65536, label=f"visible {uncertain_phase}/{failure_kind} journal",
                )
                assert json.loads(visible)["phase"] == uncertain_phase

            # Reopen the pinned layout to model a fresh recovery process.
            with GeoIPTransactionFS(state) as recovery_fs:
                _tx_recover_locked(
                    recovery_fs,
                    Path(document["config_path"]),
                    Path(document["artifact_path"]),
                )
                for key in ("config", "artifact"):
                    directory, target_name = locations[key]
                    assert recovery_fs.read_regular(
                        directory, target_name, limit=1024,
                        label=f"{uncertain_phase}/{failure_kind} recovered {key}",
                    ) == originals[key]
                assert recovery_fs.read_regular(
                    "geoip-transactions", "geoip-cache.transaction.json",
                    limit=65536,
                    label=f"{uncertain_phase}/{failure_kind} journal after recovery",
                ) is None


# Crash matrix for APPLYING after durable phase publication and between target mutations.
# Model restart before any replace, after the first replace but before its journal
# update, and after the first target's cleared stage reference has been journaled.
for crash_point in ("before_first_replace", "after_first_replace_before_journal", "after_first_target_journal"):
    with tempfile.TemporaryDirectory(
        prefix=f"geoip-txfs-applying-crash-{crash_point}-",
    ) as temp:
        root = Path(temp)
        state = root / "state"
        state.mkdir(mode=0o700)
        os.chmod(state, 0o700)
        operation_id = (
            "3" if crash_point == "before_first_replace"
            else "4" if crash_point == "after_first_replace_before_journal"
            else "5"
        ) + "c" * 31
        originals = {
            "config": b"crash-original-provider-config",
            "artifact": b"crash-original-geoip-cache",
        }
        candidates = {
            "config": b"crash-candidate-provider-config",
            "artifact": b"crash-candidate-geoip-cache",
        }
        locations = {
            "config": ("sources", "geoip-provider.yaml"),
            "artifact": ("cache", "geoip.dat"),
        }

        with GeoIPTransactionFS(state) as fs:
            entries = {}
            for key in ("config", "artifact"):
                directory, target_name = locations[key]
                old = originals[key]
                new = candidates[key]
                target_fd = fs.create_exclusive(directory, target_name)
                try:
                    os.write(target_fd, old)
                    os.fsync(target_fd)
                finally:
                    os.close(target_fd)
                backup_name = _tx_write_backup(
                    fs, directory, target_name, old, operation_id,
                    expected_digest=hashlib.sha256(old).hexdigest(),
                )
                stage_name = _tx_write_stage(
                    fs, directory, target_name, new, operation_id, "stage",
                )
                entries[key] = {
                    "before_sha256": hashlib.sha256(old).hexdigest(),
                    "after_sha256": hashlib.sha256(new).hexdigest(),
                    "backup_name": backup_name,
                    "stage_name": stage_name,
                }

            document = _tx_test_document(
                state, operation_id, "APPLYING",
                entries["config"], entries["artifact"],
            )
            _tx_write_journal(fs, document)

            if crash_point != "before_first_replace":
                directory, target_name = locations["config"]
                fs.replace(
                    directory, entries["config"]["stage_name"],
                    directory, target_name,
                )
                fs.fsync_file(directory, target_name)
                fs.fsync_directory(directory)

                if crash_point == "after_first_target_journal":
                    document["config"]["stage_name"] = None
                    _tx_write_journal(fs, document)

            expected_before_recovery = {
                "config": (
                    candidates["config"]
                    if crash_point != "before_first_replace"
                    else originals["config"]
                ),
                "artifact": originals["artifact"],
            }
            for key in ("config", "artifact"):
                directory, target_name = locations[key]
                assert fs.read_regular(
                    directory, target_name, limit=1024,
                    label=f"{crash_point} pre-recovery {key}",
                ) == expected_before_recovery[key]

        # A new FS context represents the restarted process. Recovery must
        # restore the original pair regardless of the precise interruption point.
        with GeoIPTransactionFS(state) as recovery_fs:
            _tx_recover_locked(
                recovery_fs,
                Path(document["config_path"]),
                Path(document["artifact_path"]),
            )
            for key in ("config", "artifact"):
                directory, target_name = locations[key]
                assert recovery_fs.read_regular(
                    directory, target_name, limit=1024,
                    label=f"{crash_point} post-recovery {key}",
                ) == originals[key]
            assert recovery_fs.read_regular(
                "geoip-transactions", "geoip-cache.transaction.json",
                limit=65536, label=f"{crash_point} journal after recovery",
            ) is None


# Public recovery must use one pinned descriptor context for lock, targets and orphan cleanup.
with tempfile.TemporaryDirectory(prefix="geoip-public-recovery-dirfd-") as temp:
    root = Path(temp)
    state = root / "state"
    sources = state / "routing" / "sources"
    cache = state / "routing" / "cache"
    tx_dir = state / "routing" / "geoip-transactions"
    for directory in (sources, cache, tx_dir):
        directory.mkdir(parents=True, mode=0o700)
        os.chmod(directory, 0o700)
    os.chmod(state / "routing", 0o700)
    os.chmod(state, 0o700)

    config_path = sources / "geoip-provider.yaml"
    artifact_path = cache / "geoip.dat"
    orphan = sources / (
        f".{config_path.name}.{'f' * 32}.stage.deadbeef"
    )
    orphan.write_bytes(b"old unreferenced stage")
    os.chmod(orphan, 0o600)
    old_time = __import__("time").time() - 48 * 60 * 60
    os.utime(orphan, (old_time, old_time))

    lock_calls = []
    real_acquire_lock = GeoIPTransactionFS.acquire_lock

    def track_pinned_lock(fs, directory, name):
        lock_calls.append((directory, name))
        return real_acquire_lock(fs, directory, name)

    # These patches make any fallback to the legacy pathname transaction path fail.
    with (
        patch.object(GeoIPTransactionFS, "acquire_lock", track_pinned_lock),
        patch.object(geoip_cache_module, "_lock", create=True, side_effect=AssertionError("legacy pathname lock used")),
        patch.object(geoip_cache_module, "_recover_locked", create=True, side_effect=AssertionError("legacy pathname recovery used")),
        patch.object(geoip_cache_module, "_cleanup_orphaned_stages", create=True, side_effect=AssertionError("legacy pathname orphan cleanup used")),
        patch.object(os, "scandir", new=_reject_path_scandir),
        patch.object(Path, "lstat", side_effect=AssertionError("pathname lstat used")),
    ):
        result = recover_geoip_cache_transaction(
            config_path=config_path,
            artifact_path=artifact_path,
            transaction_dir=tx_dir,
        )

    assert result["recovered"] is True
    assert result["orphaned_temps_removed"] == 1
    assert not orphan.exists()
    assert lock_calls == [("geoip-transactions", "geoip-cache.lock")]
    assert result["journal"] == str(tx_dir / "geoip-cache.transaction.json")


# Descriptor-relative public recovery rejects a symlink target before reading or cleanup.
with tempfile.TemporaryDirectory(prefix="geoip-public-recovery-symlink-") as temp:
    root = Path(temp)
    state = root / "state"
    sources = state / "routing" / "sources"
    cache = state / "routing" / "cache"
    tx_dir = state / "routing" / "geoip-transactions"
    for directory in (sources, cache, tx_dir):
        directory.mkdir(parents=True, mode=0o700)
        os.chmod(directory, 0o700)
    os.chmod(state / "routing", 0o700)
    os.chmod(state, 0o700)
    outside = root / "operator-file"
    outside.write_bytes(b"operator data")
    os.chmod(outside, 0o600)
    config_path = sources / "geoip-provider.yaml"
    config_path.symlink_to(outside)
    try:
        recover_geoip_cache_transaction(
            config_path=config_path,
            artifact_path=cache / "geoip.dat",
            transaction_dir=tx_dir,
        )
    except GeoIPTransactionError:
        pass
    else:
        raise AssertionError("public descriptor-relative recovery accepted a symlink target")
    assert outside.read_bytes() == b"operator data"
