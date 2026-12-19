#!/usr/bin/env python3
"""Disposable-filesystem tests for destination-local Restore publication."""
from __future__ import annotations

import hashlib
import os
import stat
import struct
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import backup_restore_publication as publication


def write_file(path: Path, payload: bytes, mode: int = 0o600) -> dict[str, int]:
    fd = os.open(
        path,
        os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        mode,
    )
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise AssertionError(f"short fixture write: {path}")
            view = view[written:]
        os.fchmod(fd, mode)
        os.fsync(fd)
        return publication._identity(os.fstat(fd))
    finally:
        os.close(fd)


def acl_xattr(entries: list[tuple[int, int, int]]) -> bytes:
    """Encode Linux POSIX ACL xattr v2 for an isolated fixture."""
    return struct.pack("<I", 2) + b"".join(
        struct.pack("<HHI", tag, permissions, qualifier)
        for tag, permissions, qualifier in entries
    )


def read_at(parent_fd: int, name: str) -> bytes:
    fd = os.open(
        name,
        os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
        dir_fd=parent_fd,
    )
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AssertionError(f"fixture entry is not a regular file: {name}")
        return os.pread(fd, st.st_size, 0)
    finally:
        os.close(fd)


def fixture(base: Path, operation_id: str):
    destination = base / f"destination-{operation_id}"
    staging = base / f"staging-{operation_id}"
    destination.mkdir(mode=0o700)
    staging.mkdir(mode=0o700)
    os.chmod(destination, 0o700)
    os.chmod(staging, 0o700)

    (staging / "opt").mkdir(mode=0o700)
    (staging / "opt" / "app").mkdir(mode=0o700)
    before_payload = b"before-config-state\n"
    after_payload = b"new-config-state-from-stage\n"
    write_file(destination / "settings.yml", before_payload, 0o640)
    write_file(staging / "opt" / "app" / "settings.yml", after_payload, 0o600)

    parent_fd = os.open(
        destination,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
    )
    staging_fd = os.open(
        staging,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
    )
    staged_fd = publication.open_staged_regular_file(
        staging_fd, "opt/app/settings.yml"
    )
    return {
        "operation_id": operation_id,
        "destination": destination,
        "staging": staging,
        "parent_fd": parent_fd,
        "staging_fd": staging_fd,
        "staged_fd": staged_fd,
        "parent_identity": publication._identity(os.fstat(parent_fd)),
        "before_identity": publication._identity(os.stat(destination / "settings.yml", follow_symlinks=False)),
        "before_payload": before_payload,
        "after_payload": after_payload,
        "before_sha256": hashlib.sha256(before_payload).hexdigest(),
        "after_sha256": hashlib.sha256(after_payload).hexdigest(),
        "temporary_name": publication.resource_temp_name(operation_id, 0),
        "target_name": "settings.yml",
        "expected_size": len(after_payload),
    }


def close_fixture(item) -> None:
    for key in ("staged_fd", "staging_fd", "parent_fd"):
        fd = item.get(key)
        if isinstance(fd, int) and fd >= 0:
            os.close(fd)
            item[key] = None


def prepare(item) -> dict[str, object]:
    return publication.prepare_destination_file(
        item["staged_fd"],
        item["parent_fd"],
        str(item["destination"]),
        item["parent_identity"],
        item["operation_id"],
        0,
        target_name=item["target_name"],
        before_identity=item["before_identity"],
        before_sha256=item["before_sha256"],
        after_sha256=item["after_sha256"],
        expected_size=item["expected_size"],
    )


def classify(item, expected_identity=None):
    return publication.classify_file_exchange(
        item["parent_fd"],
        str(item["destination"]),
        item["parent_identity"],
        item["target_name"],
        item["temporary_name"],
        before_state="present",
        before_identity=item["before_identity"],
        before_sha256=item["before_sha256"],
        expected_identity=expected_identity,
        after_sha256=item["after_sha256"],
        expected_size=item["expected_size"],
    )


def exchange(item, expected_identity):
    return publication.exchange_prepared_file(
        item["parent_fd"],
        str(item["destination"]),
        item["parent_identity"],
        item["target_name"],
        item["temporary_name"],
        before_state="present",
        before_identity=item["before_identity"],
        before_sha256=item["before_sha256"],
        expected_identity=expected_identity,
        after_sha256=item["after_sha256"],
        expected_size=item["expected_size"],
    )


def rollback(item, expected_identity):
    return publication.rollback_file_exchange(
        item["parent_fd"],
        str(item["destination"]),
        item["parent_identity"],
        item["target_name"],
        item["temporary_name"],
        before_state="present",
        before_identity=item["before_identity"],
        before_sha256=item["before_sha256"],
        expected_identity=expected_identity,
        after_sha256=item["after_sha256"],
        expected_size=item["expected_size"],
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-publication-") as raw:
        base = Path(raw)

        # Destination-local preparation copies only staged bytes. Existing
        # target owner/group/mode are preserved; archive/stage metadata is not.
        normal = fixture(base, "1" * 32)
        try:
            prepared = prepare(normal)
            assert prepared["classification"] == "prepared"
            expected_identity = prepared["expected_identity"]
            assert expected_identity["device"] == normal["parent_identity"]["device"]
            assert expected_identity["uid"] == normal["before_identity"]["uid"]
            assert expected_identity["gid"] == normal["before_identity"]["gid"]
            assert expected_identity["mode"] == normal["before_identity"]["mode"] == 0o640
            assert expected_identity["size"] == len(normal["after_payload"])
            assert (normal["destination"] / normal["temporary_name"]).read_bytes() == normal["after_payload"]
            assert (normal["destination"] / normal["target_name"]).read_bytes() == normal["before_payload"]

            state = classify(normal, expected_identity)
            assert state["classification"] == "prepared", state

            published = exchange(normal, expected_identity)
            assert published["classification"] == "applied", published
            assert read_at(normal["parent_fd"], normal["target_name"]) == normal["after_payload"]
            assert read_at(normal["parent_fd"], normal["temporary_name"]) == normal["before_payload"]

            # Repeated apply observes APPLIED instead of exchanging a second time.
            repeated_apply = exchange(normal, expected_identity)
            assert repeated_apply["classification"] == "applied"
            assert repeated_apply["already_applied"] is True
            assert read_at(normal["parent_fd"], normal["target_name"]) == normal["after_payload"]

            restored = rollback(normal, expected_identity)
            assert restored["classification"] == "rolled_back"
            assert restored["already_rolled_back"] is False
            assert read_at(normal["parent_fd"], normal["target_name"]) == normal["before_payload"]
            assert read_at(normal["parent_fd"], normal["temporary_name"]) == normal["after_payload"]

            # Repeated rollback is idempotent and keeps the known swap evidence.
            repeated_rollback = rollback(normal, expected_identity)
            assert repeated_rollback["classification"] == "rolled_back"
            assert repeated_rollback["already_rolled_back"] is True
            assert repeated_rollback["swap_retained"] is True
            assert read_at(normal["parent_fd"], normal["target_name"]) == normal["before_payload"]
        finally:
            close_fixture(normal)

        # Crash after the atomic syscall but before result/read-back is
        # independently rediscovered as APPLIED from the target and swap.
        crash = fixture(base, "2" * 32)
        try:
            prepared = prepare(crash)
            expected_identity = prepared["expected_identity"]
            real_exchange = publication._rename_exchange

            def exchange_then_crash(fd: int, first: str, second: str) -> None:
                real_exchange(fd, first, second)
                raise RuntimeError("injected crash after renameat2 before read-back")

            with mock.patch.object(publication, "_rename_exchange", side_effect=exchange_then_crash):
                try:
                    exchange(crash, expected_identity)
                except RuntimeError as exc:
                    assert "injected crash" in str(exc)
                else:
                    raise AssertionError("publication crash injection did not fire")
            rediscovered = classify(crash, expected_identity)
            assert rediscovered["classification"] == "applied", rediscovered
        finally:
            close_fixture(crash)

        # Target drift after Observe/Plan blocks preparation before it creates
        # a destination-local temp file.
        stale = fixture(base, "3" * 32)
        try:
            (stale["destination"] / "settings.yml").write_bytes(b"external-change\n")
            try:
                prepare(stale)
            except publication.RestorePublicationError as exc:
                assert "changed after Observe/Plan" in str(exc)
            else:
                raise AssertionError("stale destination unexpectedly prepared")
            assert not (stale["destination"] / stale["temporary_name"]).exists()
        finally:
            close_fixture(stale)

        # An existing operation swap name is never overwritten.
        collision = fixture(base, "4" * 32)
        try:
            marker = b"operator-owned collision"
            write_file(collision["destination"] / collision["temporary_name"], marker)
            try:
                prepare(collision)
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("existing operation swap name was overwritten")
            assert (collision["destination"] / collision["temporary_name"]).read_bytes() == marker
            assert (collision["destination"] / "settings.yml").read_bytes() == collision["before_payload"]
        finally:
            close_fixture(collision)

        # A symlink or hard link at the destination is rejected without
        # following or mutating the referenced object.
        symlink_target = fixture(base, "5" * 32)
        try:
            outside = base / "outside-target"
            outside.write_bytes(b"operator data")
            (symlink_target["destination"] / "settings.yml").unlink()
            (symlink_target["destination"] / "settings.yml").symlink_to(outside)
            try:
                prepare(symlink_target)
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("symlink destination unexpectedly prepared")
            assert outside.read_bytes() == b"operator data"
            assert not (symlink_target["destination"] / symlink_target["temporary_name"]).exists()
        finally:
            close_fixture(symlink_target)

        hardlink_target = fixture(base, "6" * 32)
        try:
            second = hardlink_target["destination"] / "second-link"
            os.link(
                hardlink_target["destination"] / "settings.yml",
                second,
                follow_symlinks=False,
            )
            try:
                prepare(hardlink_target)
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("hard-linked destination unexpectedly prepared")
            assert (hardlink_target["destination"] / "settings.yml").read_bytes() == hardlink_target["before_payload"]
        finally:
            close_fixture(hardlink_target)

        # Symlinked or hard-linked staged sources are rejected by the
        # descriptor-relative stage opener.
        staged_link = fixture(base, "7" * 32)
        try:
            source = staged_link["staging"] / "opt" / "app" / "settings.yml"
            outside = base / "stage-outside"
            outside.write_bytes(b"outside")
            source.unlink()
            source.symlink_to(outside)
            try:
                publication.open_staged_regular_file(
                    staged_link["staging_fd"], "opt/app/settings.yml"
                )
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("symlinked staged file unexpectedly opened")
        finally:
            close_fixture(staged_link)

        staged_hardlink = fixture(base, "8" * 32)
        try:
            source = staged_hardlink["staging"] / "opt" / "app" / "settings.yml"
            other = staged_hardlink["staging"] / "opt" / "app" / "other-link"
            os.link(source, other, follow_symlinks=False)
            try:
                publication.open_staged_regular_file(
                    staged_hardlink["staging_fd"], "opt/app/settings.yml"
                )
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("hard-linked staged file unexpectedly opened")
        finally:
            close_fixture(staged_hardlink)

        # Missing targets remain blocked; this primitive never creates them.
        absent = fixture(base, "9" * 32)
        try:
            (absent["destination"] / "settings.yml").unlink()
            try:
                prepare(absent)
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("absent destination unexpectedly prepared")
            state = publication.classify_file_exchange(
                absent["parent_fd"],
                str(absent["destination"]),
                absent["parent_identity"],
                absent["target_name"],
                absent["temporary_name"],
                before_state="absent",
                before_identity=None,
                before_sha256=None,
                expected_identity=None,
                after_sha256=absent["after_sha256"],
                expected_size=absent["expected_size"],
            )
            assert state["classification"] == "absent_unchanged"
            try:
                publication.exchange_prepared_file(
                    absent["parent_fd"],
                    str(absent["destination"]),
                    absent["parent_identity"],
                    absent["target_name"],
                    absent["temporary_name"],
                    before_state="absent",
                    before_identity=absent["before_identity"],
                    before_sha256=absent["before_sha256"],
                    expected_identity={},
                    after_sha256=absent["after_sha256"],
                    expected_size=absent["expected_size"],
                )
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("publication accepted an absent-before target")
            assert not (absent["destination"] / "settings.yml").exists()
        finally:
            close_fixture(absent)

        # A replaced parent pathname is rejected even when the original
        # pinned FD still references the retained original directory.
        parent_swap = fixture(base, "a" * 32)
        parent_fd = parent_swap["parent_fd"]
        try:
            prepared = prepare(parent_swap)
            original = parent_swap["destination"]
            moved = original.with_name(original.name + "-retained")
            original.rename(moved)
            original.mkdir(mode=0o700)
            (original / "settings.yml").write_bytes(b"new-parent-actor\n")
            try:
                exchange(parent_swap, prepared["expected_identity"])
            except publication.RestorePublicationError as exc:
                assert "parent" in str(exc)
            else:
                raise AssertionError("publication accepted a replaced destination parent path")
            assert read_at(parent_fd, "settings.yml") == parent_swap["before_payload"]
            assert read_at(parent_fd, parent_swap["temporary_name"]) == parent_swap["after_payload"]
            assert (original / "settings.yml").read_bytes() == b"new-parent-actor\n"
        finally:
            close_fixture(parent_swap)

        # A target replacement at the final syscall boundary may still race
        # the kernel name exchange. Post-read-back must classify it as
        # RECOVERY_REQUIRED and preserve the operator's object under the swap
        # name and the original pre-state under the retained fixture name.
        race = fixture(base, "b" * 32)
        try:
            prepared = prepare(race)
            real_exchange = publication._rename_exchange

            def external_actor_then_exchange(fd: int, first: str, second: str) -> None:
                retained = race["destination"] / "operator-retained"
                os.rename(
                    first, retained,
                    src_dir_fd=fd, dst_dir_fd=fd,
                )
                write_file(race["destination"] / first, b"race-actor\n")
                real_exchange(fd, first, second)

            with mock.patch.object(publication, "_rename_exchange", side_effect=external_actor_then_exchange):
                result = exchange(race, prepared["expected_identity"])
            assert result["classification"] == "recovery_required", result
            assert result["unexpected_state_preserved"] is True
            assert read_at(race["parent_fd"], race["target_name"]) == race["after_payload"]
            assert read_at(race["parent_fd"], race["temporary_name"]) == b"race-actor\n"
            assert (race["destination"] / "operator-retained").read_bytes() == race["before_payload"]
            try:
                rollback(race, prepared["expected_identity"])
            except publication.RestorePublicationError:
                pass
            else:
                raise AssertionError("rollback changed an externally substituted ambiguous state")
        finally:
            close_fixture(race)

        # A short positive write is legal: the copy loop must finish the
        # remaining bytes and verify the completed destination-local swap.
        short_write = fixture(base, "d" * 32)
        try:
            real_write = os.write
            write_calls = 0

            def short_then_complete(fd: int, data) -> int:
                nonlocal write_calls
                write_calls += 1
                if write_calls == 1:
                    return real_write(fd, bytes(data[:max(1, len(data) // 2)]))
                return real_write(fd, data)

            with mock.patch.object(publication.os, "write", side_effect=short_then_complete):
                short_prepared = prepare(short_write)
            assert short_prepared["classification"] == "prepared"
            assert read_at(short_write["parent_fd"], short_write["temporary_name"]) == short_write["after_payload"]
        finally:
            close_fixture(short_write)

        # A zero write and a file-fsync failure leave both target and swap
        # evidence intact; neither is treated as a prepared publication.
        zero_write = fixture(base, "e" * 32)
        try:
            with mock.patch.object(publication.os, "write", return_value=0):
                try:
                    prepare(zero_write)
                except publication.RestorePublicationError as exc:
                    assert "short write" in str(exc)
                else:
                    raise AssertionError("zero-length destination write unexpectedly succeeded")
            assert read_at(zero_write["parent_fd"], zero_write["target_name"]) == zero_write["before_payload"]
            assert (zero_write["destination"] / zero_write["temporary_name"]).exists()
        finally:
            close_fixture(zero_write)

        fsync_failure = fixture(base, "f" * 32)
        try:
            real_fsync = os.fsync

            def fail_regular_file_fsync(fd: int) -> None:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError("injected destination swap fsync failure")
                real_fsync(fd)

            with mock.patch.object(publication.os, "fsync", side_effect=fail_regular_file_fsync):
                try:
                    prepare(fsync_failure)
                except OSError as exc:
                    assert "fsync" in str(exc)
                else:
                    raise AssertionError("destination file fsync failure was not observed")
            assert read_at(fsync_failure["parent_fd"], fsync_failure["target_name"]) == fsync_failure["before_payload"]
            assert read_at(fsync_failure["parent_fd"], fsync_failure["temporary_name"]) == fsync_failure["after_payload"]
        finally:
            close_fixture(fsync_failure)

        # A regular file that grants group write is outside the exclusive
        # target namespace even when its containing directory is private.
        unsafe_target = fixture(base, "0" * 32)
        try:
            target_path = unsafe_target["destination"] / unsafe_target["target_name"]
            os.chmod(target_path, 0o660)
            unsafe_target["before_identity"] = publication._identity(
                os.stat(target_path, follow_symlinks=False)
            )
            try:
                prepare(unsafe_target)
            except publication.RestorePublicationError as exc:
                assert "group/world-writable" in str(exc)
            else:
                raise AssertionError("group-writable target file was accepted")
            assert read_at(unsafe_target["parent_fd"], unsafe_target["target_name"]) == unsafe_target["before_payload"]
            assert not (unsafe_target["destination"] / unsafe_target["temporary_name"]).exists()
        finally:
            close_fixture(unsafe_target)

        # DAC guard narrows publication to the effective user's protected
        # namespace; group/world-writable destination parents are refused.
        unsafe_namespace = fixture(base, "c" * 32)
        try:
            os.chmod(unsafe_namespace["destination"], 0o770)
            try:
                prepare(unsafe_namespace)
            except publication.RestorePublicationError as exc:
                assert "group/world-writable" in str(exc) or "immutable identity" in str(exc)
            else:
                raise AssertionError("group-writable destination namespace was accepted")
            assert read_at(unsafe_namespace["parent_fd"], unsafe_namespace["target_name"]) == unsafe_namespace["before_payload"]
        finally:
            close_fixture(unsafe_namespace)

        # A named-user access ACL that effectively grants write is reflected
        # through the POSIX ACL mask in the group-class mode bits and is refused.
        acl_target = fixture(base, "10101010101010101010101010101010")
        try:
            target_path = acl_target["destination"] / acl_target["target_name"]
            named_uid = (os.geteuid() + 12345) % 0xFFFFFFFE
            os.setxattr(
                target_path,
                "system.posix_acl_access",
                acl_xattr([
                    (0x01, 0o6, 0xFFFFFFFF),  # ACL_USER_OBJ
                    (0x02, 0o6, named_uid),   # ACL_USER: rw
                    (0x04, 0o4, 0xFFFFFFFF),  # ACL_GROUP_OBJ
                    (0x10, 0o6, 0xFFFFFFFF),  # ACL_MASK: rw
                    (0x20, 0o0, 0xFFFFFFFF),  # ACL_OTHER
                ]),
                follow_symlinks=False,
            )
            acl_target["before_identity"] = publication._identity(
                os.stat(target_path, follow_symlinks=False)
            )
            assert acl_target["before_identity"]["mode"] & 0o020
            try:
                prepare(acl_target)
            except publication.RestorePublicationError as exc:
                assert "group/world-writable" in str(exc)
            else:
                raise AssertionError("an access ACL's effective named-user write grant was accepted")
            assert read_at(
                acl_target["parent_fd"], acl_target["target_name"]
            ) == acl_target["before_payload"]
        finally:
            close_fixture(acl_target)

        # A default ACL on the destination parent is inherited by a new swap,
        # but the create mode and final fchmod must keep its ACL mask read-only.
        default_acl = fixture(base, "20202020202020202020202020202020")
        try:
            parent = default_acl["destination"]
            named_uid = (os.geteuid() + 23456) % 0xFFFFFFFE
            os.setxattr(
                parent,
                "system.posix_acl_default",
                acl_xattr([
                    (0x01, 0o7, 0xFFFFFFFF),  # ACL_USER_OBJ
                    (0x02, 0o7, named_uid),   # ACL_USER: rwx
                    (0x04, 0o5, 0xFFFFFFFF),  # ACL_GROUP_OBJ
                    (0x10, 0o7, 0xFFFFFFFF),  # ACL_MASK: rwx
                    (0x20, 0o0, 0xFFFFFFFF),  # ACL_OTHER
                ]),
                follow_symlinks=False,
            )
            assert stat.S_IMODE(os.stat(parent).st_mode) == 0o700
            prepared = prepare(default_acl)
            swap_path = parent / default_acl["temporary_name"]
            swap_st = os.stat(swap_path, follow_symlinks=False)
            assert stat.S_IMODE(swap_st.st_mode) == default_acl["before_identity"]["mode"]
            acl = os.getxattr(swap_path, "system.posix_acl_access", follow_symlinks=False)
            entries = [
                struct.unpack_from("<HHI", acl, offset)
                for offset in range(4, len(acl), 8)
            ]
            acl_mask = next(permissions for tag, permissions, _ in entries if tag == 0x10)
            named_entry = next(
                permissions for tag, permissions, qualifier in entries
                if tag == 0x02 and qualifier == named_uid
            )
            assert named_entry & 0o2
            assert not (acl_mask & 0o2), entries
            assert not (stat.S_IMODE(swap_st.st_mode) & 0o020)
            assert prepared["classification"] == "prepared"
        finally:
            close_fixture(default_acl)

        # A group-writable ancestor above the pinned destination directory is
        # rejected even when the immediate target parent is private. The
        # root-owned sticky /tmp ancestor remains valid for test fixtures.
        unsafe_ancestor = fixture(base, "30303030303030303030303030303030")
        try:
            os.chmod(base, 0o770)
            try:
                prepare(unsafe_ancestor)
            except publication.RestorePublicationError as exc:
                assert ("ancestor" in str(exc) and "writable" in str(exc)) or "destination parent path no longer resolves" in str(exc)
            else:
                raise AssertionError("a group-writable ancestor above filesystem_root was accepted")
            assert read_at(
                unsafe_ancestor["parent_fd"], unsafe_ancestor["target_name"]
            ) == unsafe_ancestor["before_payload"]
        finally:
            os.chmod(base, 0o700)
            close_fixture(unsafe_ancestor)

    print("Descriptor-relative Restore publication/rollback filesystem tests passed.")


if __name__ == "__main__":
    main()
