#!/usr/bin/env python3
"""Behavioral fixtures for the pinned eGamesAPI OCI/Compose admission patch."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import shlex
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import dependency_lock_gate
import dependency_lock_producer

SPEC = importlib.util.spec_from_file_location(
    "egamesapi_digest_admission",
    ROOT / "lib" / "egamesapi-digest-admission.py",
)
assert SPEC is not None and SPEC.loader is not None
admission = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = admission
SPEC.loader.exec_module(admission)

PREFILL_SPEC = importlib.util.spec_from_file_location(
    "egamesapi_prefill",
    ROOT / "lib" / "egamesapi-prefill.py",
)
assert PREFILL_SPEC is not None and PREFILL_SPEC.loader is not None
prefill = importlib.util.module_from_spec(PREFILL_SPEC)
sys.modules[PREFILL_SPEC.name] = prefill
PREFILL_SPEC.loader.exec_module(prefill)


def fixture_shell(compose_images: list[str], compose_calls: int) -> str:
    lines = ["#!/usr/bin/env bash", "set -e", "cat <<'COMPOSE_YAML'"]
    lines.extend(["services:"])
    for index, image in enumerate(compose_images):
        lines.extend([f"  service-{index}:", f"    image: {image}"])
    lines.append("COMPOSE_YAML")
    lines.extend(["cd /opt/remnawave"])
    for _ in range(compose_calls):
        lines.append("docker compose up -d > /dev/null 2>&1 &")
    return "\n".join(lines) + "\n"


def make_checkout(base: pathlib.Path, *, panel_node_bad_count: bool = False):
    root = base / "egamesapi-source"
    root.mkdir(mode=0o700)
    panel_node_images = [
        "postgres:18.6",
        "remnawave/backend:3",
        "valkey/valkey:9.1.2-alpine",
        "nginx:1.30",
        "remnawave/subscription-page:latest",
        "remnawave/node:latest",
    ]
    if panel_node_bad_count:
        panel_node_images = panel_node_images[:-1]
    fixtures = {
        "install_remnawave.sh": textwrap.dedent('''\
            #!/usr/bin/env bash
            set -Eeuo pipefail
            check_root() { :; }
            check_update_status() { :; }
            show_menu() { :; }
            show_install_menu() { :; }
            reading() { echo "unexpected interactive read" >> "$READ_LOG"; printf -v "$2" '3'; }
            load_install_panel_node_module() { :; }
            load_api_module() { :; }
            installation() { printf '%s/%s/%s' "$OPTION" "$INSTALL_OPTION" "$WEBSERVER_OPTION" > "$SELECTED_PATH"; }
            load_add_node_module() { echo "add-node bypass" > "$UNSUPPORTED_PATH"; }
            add_node_to_panel() { echo "add-node invoked" > "$UNSUPPORTED_PATH"; }
            load_manage_panel_module() { echo "manage-panel bypass" > "$UNSUPPORTED_PATH"; }
            show_manage_panel_menu() { echo "manage-panel invoked" > "$UNSUPPORTED_PATH"; }
            # Web server selection
            show_webserver_select() {
                echo -e ""
                echo -e "${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}"
                echo -e ""
                echo -e "${COLOR_YELLOW}1. Nginx${COLOR_RESET}"
                echo -e "${COLOR_YELLOW}2. Caddy${COLOR_RESET}"
                echo -e ""
                echo -e "${COLOR_YELLOW}0. ${LANG[EXIT]}${COLOR_RESET}"
                echo -e ""
                reading "${LANG[SELECT_WEBSERVER_PROMPT]}" WEBSERVER_OPTION
            }
            manage_install() {
                show_install_menu
                reading "${LANG[INSTALL_PROMPT]}" INSTALL_OPTION || return 0
                case $INSTALL_OPTION in
                    1)
                        show_webserver_select
                        case $WEBSERVER_OPTION in
                            1) load_install_panel_node_module; load_api_module; installation ;;
                            2) echo "Caddy bypass" > "$UNSUPPORTED_PATH" ;;
                        esac
                        ;;
                    3) load_add_node_module; load_api_module; add_node_to_panel ;;
                esac
            }
            check_update_status
            show_menu

            reading "${LANG[PROMPT_ACTION]}" OPTION

            case $OPTION in
                1) manage_install ;;
                3) load_manage_panel_module; show_manage_panel_menu ;;
            esac
            '''),

        "src/nginx/install_panel_node.sh": fixture_shell(panel_node_images, 2),
        "src/nginx/install_panel.sh": fixture_shell([
            "postgres:18.6",
            "remnawave/backend:3",
            "valkey/valkey:9.1.2-alpine",
            "nginx:1.30",
            "remnawave/subscription-page:latest",
        ], 2),
        "src/nginx/install_node.sh": fixture_shell([
            "nginx:1.30",
            "remnawave/node:latest",
        ], 1),
        "src/nginx/install_sub.sh": fixture_shell([
            "nginx:1.30",
            "remnawave/subscription-page:latest",
        ], 1),
        "src/modules/tinyauth.sh": textwrap.dedent('''\
            #!/usr/bin/env bash
            tinyauth_setup() {
                local tinyauth_image="ghcr.io/maposia/remnawave-tinyauth:v5"
                docker run --rm "$tinyauth_image" user create
            }
            tinyauth_compose_service() {
                cat <<'TINYAUTH_COMPOSE'
            services:
              tinyauth:
                image: ghcr.io/maposia/remnawave-tinyauth:v5
            TINYAUTH_COMPOSE
            }
            '''),
    }
    for relative, content in fixtures.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        os.chmod(path, 0o644)

    def git(*args: str):
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            text=True,
            capture_output=True,
            check=False,
            env={
                **os.environ,
                "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00",
                "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00",
            },
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    git("init", "-q")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-qm", "pinned upstream fixture")
    commit = git("rev-parse", "HEAD")
    tree = git("rev-parse", "HEAD^{tree}")
    blobs = {
        relative: admission._git_blob_sha(content.encode("utf-8"))
        for relative, content in fixtures.items()
    }
    return root, commit, tree, blobs, fixtures


def fake_resolver(reference: str, dependency_id: str, policy: str, architecture: str):
    registry = "docker.io"
    source = reference
    if source.startswith("ghcr.io/"):
        registry = "ghcr.io"
        source = source[len("ghcr.io/"):]
    final = source.rsplit("/", 1)[-1]
    repository_leaf, version = final.rsplit(":", 1)
    parent = source.rsplit("/", 1)[0] if "/" in source else ""
    repository_path = f"{parent}/{repository_leaf}" if parent else repository_leaf
    if registry == "docker.io" and "/" not in repository_path:
        repository_path = "library/" + repository_path
    repository = f"{registry}/{repository_path}"
    digest = "sha256:" + hashlib.sha256(reference.encode("utf-8")).hexdigest()
    return {
        "id": dependency_id,
        "kind": "oci-image",
        "selection": {"policy": policy, "requested": version},
        "resolved": {
            "repository": repository,
            "version": version,
            "digest": digest,
            "reference": f"{repository}@{digest}",
            "architecture": architecture,
        },
    }


class EGamesAPIDigestAdmissionTests(unittest.TestCase):
    def test_patches_all_immutable_images_and_all_compose_up_calls(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-test-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, _fixtures = make_checkout(base)
            result = admission.patch_pinned_checkout(
                root,
                lock_dir=root / "locks",
                expected_commit=commit,
                expected_tree=tree,
                expected_blobs=blobs,
                resolver=fake_resolver,
                platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                allowed_projects=("/opt/remnawave", "/opt/remnanode", "/opt/subscription"),
                temp_root="/run",
            )
            assert result["status"] == "READY"
            assert result["source_commit"] == commit
            assert result["source_tree"] == tree
            assert result["image_count"] == 7
            assert result["compose_up_call_count"] == 6
            assert result["compose_file_count"] == 4
            lock_path = pathlib.Path(result["lock_path"])
            assert lock_path.is_file()
            assert lock_path.stat().st_mode & 0o777 == 0o600
            lock, lock_raw = dependency_lock_gate.load_lock_file_with_bytes(str(lock_path))
            assert hashlib.sha256(lock_raw).hexdigest() == result["lock_sha256"]
            assert len([item for item in lock["dependencies"] if item["kind"] == "oci-image"]) == 7
            assert any(item["kind"] == "git-source" for item in lock["dependencies"])

            expected_refs = {
                reference: fake_resolver(reference, dependency_id, policy, "amd64")["resolved"]["reference"]
                for reference, dependency_id, policy in admission.IMAGE_SPECS
            }
            total_image_lines = 0
            for relative in admission.IMAGE_OCCURRENCES:
                content = (root / relative).read_text(encoding="utf-8")
                image_lines = __import__("re").findall(
                    r"(?m)^[ \t]*image:[ \t]*([^ \t\r\n]+)", content
                )
                total_image_lines += len(image_lines)
                assert image_lines
                assert all(image.endswith("@sha256:" + image.rsplit("@sha256:", 1)[-1]) for image in image_lines)
                for reference, digest_ref in expected_refs.items():
                    assert reference not in content
                    if digest_ref in content:
                        assert digest_ref in lock_raw.decode("utf-8")
            assert total_image_lines == 16

            panel_node = (root / "src/nginx/install_panel_node.sh").read_text(encoding="utf-8")
            panel = (root / "src/nginx/install_panel.sh").read_text(encoding="utf-8")
            node = (root / "src/nginx/install_node.sh").read_text(encoding="utf-8")
            subscription = (root / "src/nginx/install_sub.sh").read_text(encoding="utf-8")
            tiny = (root / "src/modules/tinyauth.sh").read_text(encoding="utf-8")
            assert panel_node.count("server_deployment_compose_up up -d") == 2
            assert panel.count("server_deployment_compose_up up -d") == 2
            assert node.count("server_deployment_compose_up up -d") == 1
            assert subscription.count("server_deployment_compose_up up -d") == 1
            assert "docker compose up" not in panel_node + panel + node + subscription
            assert "ghcr.io/maposia/remnawave-tinyauth:v5" not in tiny
            assert tiny.count("@sha256:") == 2
            patched_main = (root / "install_remnawave.sh").read_text(encoding="utf-8")
            assert patched_main.count("server_deployment_compose_up()") == 1
            assert 'docker compose --project-directory "$project_dir" --file "$compose_file" config --format json' in patched_main
            assert 'docker compose --project-directory "$project_dir" --file "$rendered" "$@"' in patched_main

    def test_digest_reference_validation_matrix(self):
        digest = "sha256:" + "a" * 64
        admission._validate_immutable_image_reference("docker.io/library/postgres@" + digest, "digest-only")
        admission._validate_immutable_image_reference(
            "registry.example:5000/team/platform/postgres@" + digest, "registry-port-and-multi-segment"
        )
        admission._validate_immutable_image_reference("localhost:5000/team/postgres@" + digest, "localhost-port")
        invalid = (
            "docker.io/library/postgres:18.6",
            "docker.io/library/postgres:18.6@" + digest,
            "docker.io/library/postgres@sha256:abc",
            "docker.io/library/postgres@sha512:" + "a" * 128,
            "docker.io/library/postgres@" + digest + "@sha256:" + "b" * 64,
            "@" + digest,
            "docker.io/library/postgres@",
            "docker.io//postgres@" + digest,
            "registry.example:abc/team/postgres@" + digest,
            "registry.example:0/team/postgres@" + digest,
            "registry.example:65536/team/postgres@" + digest,
            "registry.example:05000/team/postgres@" + digest,
            "registry.example:5000:2/team/postgres@" + digest,
            "reg!stry.example:5000/team/postgres@" + digest,
            "registry..example/team/postgres@" + digest,
            "docker.io/library/postgres:18.6@" + digest,
            "docker.io/library/../postgres@" + digest,
            "docker.io/library/постгрес@" + digest,
            "docker.io/library/post gres@" + digest,
            "docker.io/library/postgres\n@" + digest,
            "docker.io/library/postgres@" + digest.upper(),
        )
        for reference in invalid:
            with self.subTest(reference=reference):
                with self.assertRaises(admission.DigestAdmissionError):
                    admission._validate_immutable_image_reference(reference, "negative-case")

    def test_all_seven_resolved_image_mappings_are_immutable(self):
        for reference, dependency_id, policy in admission.IMAGE_SPECS:
            resolved = fake_resolver(reference, dependency_id, policy, "amd64")
            record = resolved["resolved"]
            admission._validate_immutable_image_reference(record["reference"], dependency_id)
            repository, digest = record["reference"].rsplit("@", 1)
            assert record["repository"] == repository
            assert record["digest"] == digest
            assert record["architecture"] == "amd64"
            assert resolved["kind"] == "oci-image"
            assert resolved["selection"]["policy"] == policy

    def test_resolver_cannot_substitute_another_repository(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-wrong-repository-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)

            def wrong_repository_resolver(reference, dependency_id, policy, architecture):
                entry = fake_resolver(reference, dependency_id, policy, architecture)
                digest = entry["resolved"]["digest"]
                entry["resolved"]["repository"] = "docker.io/attacker/replacement"
                entry["resolved"]["reference"] = "docker.io/attacker/replacement@" + digest
                return entry

            with self.assertRaisesRegex(admission.DigestAdmissionError, "repository, digest, tag, policy or platform mismatch"):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit=commit,
                    expected_tree=tree,
                    expected_blobs=blobs,
                    resolver=wrong_repository_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            for relative, original in fixtures.items():
                assert (root / relative).read_text(encoding="utf-8") == original
            assert not (root / "locks").exists()


    def test_existing_lock_reuse_requires_directory_durability_reconciliation(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-lock-reconcile-") as temp:
            base = pathlib.Path(temp)
            lock_dir = base / "shared-locks"
            first_base = base / "first"
            second_base = base / "second"
            first_base.mkdir(mode=0o700)
            second_base.mkdir(mode=0o700)
            first_root, first_commit, first_tree, first_blobs, _ = make_checkout(first_base)
            first = admission.patch_pinned_checkout(
                first_root,
                lock_dir=lock_dir,
                expected_commit=first_commit,
                expected_tree=first_tree,
                expected_blobs=first_blobs,
                resolver=fake_resolver,
                platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            )
            original_lock = pathlib.Path(first["lock_path"]).read_bytes()
            second_root, second_commit, second_tree, second_blobs, fixtures = make_checkout(second_base)
            real_publish = admission._publish_idempotent_lock
            real_fsync = os.fsync

            def fail_reuse_directory_fsync(path, payload):
                def fail_directory_only(fd):
                    if stat.S_ISDIR(os.fstat(fd).st_mode):
                        raise OSError("injected directory fsync failure during lock reuse")
                    return real_fsync(fd)

                with mock.patch.object(admission.os, "fsync", side_effect=fail_directory_only):
                    return real_publish(path, payload)

            with mock.patch.object(admission, "_publish_idempotent_lock", side_effect=fail_reuse_directory_fsync):
                with self.assertRaisesRegex(admission.DigestAdmissionError, "existing digest admission lock is unsafe"):
                    admission.patch_pinned_checkout(
                        second_root,
                        lock_dir=lock_dir,
                        expected_commit=second_commit,
                        expected_tree=second_tree,
                        expected_blobs=second_blobs,
                        resolver=fake_resolver,
                        platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                    )

            for relative, original in fixtures.items():
                self.assertEqual((second_root / relative).read_text(encoding="utf-8"), original)
            self.assertEqual(pathlib.Path(first["lock_path"]).read_bytes(), original_lock)
            self.assertEqual(len(list(lock_dir.glob("*.json"))), 1)
            self.assertEqual(admission._git(second_root, "status", "--porcelain"), "")


    def test_source_patch_failure_rolls_back_and_publishes_no_lock(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-patch-rollback-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)
            real_replace = os.replace
            calls = 0

            def fail_second_replace(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("injected second source replacement failure")
                return real_replace(*args, **kwargs)

            with mock.patch.object(admission.os, "replace", side_effect=fail_second_replace):
                with self.assertRaises(admission.DigestAdmissionError):
                    admission.patch_pinned_checkout(
                        root,
                        lock_dir=root / "locks",
                        expected_commit=commit,
                        expected_tree=tree,
                        expected_blobs=blobs,
                        resolver=fake_resolver,
                        platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                    )
            for relative, original in fixtures.items():
                assert (root / relative).read_text(encoding="utf-8") == original
            assert not list((root / "locks").glob("*.json"))
            assert not admission._git(root, "status", "--porcelain")

    def test_shell_syntax_failure_rolls_back_all_source_patches(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory(prefix="egamesapi-syntax-rollback-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)
            real_run = subprocess.run

            def fail_bash_syntax(args, **kwargs):
                if len(args) >= 2 and args[0] == "bash" and args[1] == "-n":
                    return SimpleNamespace(returncode=2, stdout=b"", stderr=b"injected syntax failure")
                return real_run(args, **kwargs)

            with mock.patch.object(admission.subprocess, "run", side_effect=fail_bash_syntax):
                with self.assertRaisesRegex(admission.DigestAdmissionError, "shell syntax check failed"):
                    admission.patch_pinned_checkout(
                        root,
                        lock_dir=root / "locks",
                        expected_commit=commit,
                        expected_tree=tree,
                        expected_blobs=blobs,
                        resolver=fake_resolver,
                        platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                    )

            for relative, original in fixtures.items():
                self.assertEqual((root / relative).read_text(encoding="utf-8"), original)
            self.assertFalse(list((root / "locks").glob("*.json")))
            self.assertEqual(admission._git(root, "status", "--porcelain"), "")


    def test_lock_publication_failure_rolls_back_all_source_patches(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-lock-rollback-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)
            with mock.patch.object(
                admission,
                "_publish_idempotent_lock",
                side_effect=admission.DigestAdmissionError("injected lock publication failure"),
            ):
                with self.assertRaisesRegex(admission.DigestAdmissionError, "injected lock publication failure"):
                    admission.patch_pinned_checkout(
                        root,
                        lock_dir=root / "locks",
                        expected_commit=commit,
                        expected_tree=tree,
                        expected_blobs=blobs,
                        resolver=fake_resolver,
                        platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                    )
            for relative, original in fixtures.items():
                assert (root / relative).read_text(encoding="utf-8") == original
            assert not list((root / "locks").glob("*.json"))
            assert not admission._git(root, "status", "--porcelain")

    def test_invalid_resolved_digest_fails_before_lock_or_source_publication(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-invalid-digest-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)

            def malformed_resolver(reference, dependency_id, policy, architecture):
                entry = fake_resolver(reference, dependency_id, policy, architecture)
                if dependency_id == "oci/postgres":
                    entry["resolved"]["reference"] = "docker.io/library/postgres@sha256:abc"
                return entry

            with self.assertRaises(admission.DigestAdmissionError):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit=commit,
                    expected_tree=tree,
                    expected_blobs=blobs,
                    resolver=malformed_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            assert not (root / "locks").exists(), "invalid digest must not publish a dependency lock"
            for relative, original in fixtures.items():
                assert (root / relative).read_text(encoding="utf-8") == original
            assert not admission._git(root, "status", "--porcelain")


    def test_same_pinned_inputs_reuse_the_exact_dependency_lock(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-idempotent-") as temp:
            base = pathlib.Path(temp)
            lock_dir = base / "shared-locks"
            first_base = base / "first"
            second_base = base / "second"
            first_base.mkdir(mode=0o700)
            second_base.mkdir(mode=0o700)
            first_root, first_commit, first_tree, first_blobs, _ = make_checkout(first_base)
            first = admission.patch_pinned_checkout(
                first_root, lock_dir=lock_dir, expected_commit=first_commit,
                expected_tree=first_tree, expected_blobs=first_blobs,
                resolver=fake_resolver,
                platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            )
            second_root, second_commit, second_tree, second_blobs, _ = make_checkout(second_base)
            second = admission.patch_pinned_checkout(
                second_root, lock_dir=lock_dir, expected_commit=second_commit,
                expected_tree=second_tree, expected_blobs=second_blobs,
                resolver=fake_resolver,
                platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            )
            assert first["lock_path"] == second["lock_path"]
            assert first["lock_sha256"] == second["lock_sha256"]
            assert first["lock_status"] != "REUSED"
            assert second["lock_status"] == "REUSED"
            assert len(list(lock_dir.glob("*.json"))) == 1

    def test_managed_entrypoint_forces_pinned_panel_node_nginx_only(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-managed-path-") as temp:
            base = pathlib.Path(temp)
            source_base = base / "source"
            source_base.mkdir(mode=0o700)
            root, commit, tree, blobs, _ = make_checkout(source_base)
            admission.patch_pinned_checkout(
                root,
                lock_dir=base / "locks",
                expected_commit=commit,
                expected_tree=tree,
                expected_blobs=blobs,
                resolver=fake_resolver,
                platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            )
            # This is the production patch order: digest admission leaves the
            # original selector anchor for the verified prefill patcher.
            prefill.replace_once(
                root / "install_remnawave.sh",
                prefill.WEB_SERVER_SELECT_OLD,
                prefill.WEB_SERVER_SELECT_NEW,
            )
            selected = base / "selected.txt"
            unsupported = base / "unsupported.txt"
            read_log = base / "read.log"
            env = dict(os.environ)
            env.update({
                "SERVER_DEPLOYMENT_MANAGED_INSTALL": "1",
                "SELECTED_PATH": str(selected),
                "UNSUPPORTED_PATH": str(unsupported),
                "READ_LOG": str(read_log),
            })
            run = subprocess.run(
                ["bash", str(root / "install_remnawave.sh")],
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            assert run.returncode == 0, run.stderr
            assert selected.read_text(encoding="ascii") == "1/1/1"
            assert not read_log.exists(), "managed mode must not consume interactive menu selections"
            assert not unsupported.exists(), "Caddy, Add Node and Manage Panel paths must remain unreachable"

    def test_rejects_source_identity_before_writing_or_publishing(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-test-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)
            with self.assertRaisesRegex(admission.DigestAdmissionError, "source identity mismatch"):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit="0" * 40,
                    expected_tree=tree,
                    expected_blobs=blobs,
                    resolver=fake_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            assert not (root / "locks").exists()
            assert (root / "install_remnawave.sh").read_text(encoding="utf-8") == fixtures["install_remnawave.sh"]
            assert not admission._git(root, "status", "--porcelain")

    def test_rejects_unexpected_pinned_blob_before_writing(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-test-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base)
            wrong = dict(blobs)
            wrong["install_remnawave.sh"] = "0" * 40
            with self.assertRaisesRegex(admission.DigestAdmissionError, "pinned upstream blob mismatch"):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit=commit,
                    expected_tree=tree,
                    expected_blobs=wrong,
                    resolver=fake_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            assert not (root / "locks").exists()
            assert (root / "install_remnawave.sh").read_text(encoding="utf-8") == fixtures["install_remnawave.sh"]
            assert not admission._git(root, "status", "--porcelain")

    def test_missing_image_anchor_fails_before_any_patch(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-test-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, fixtures = make_checkout(base, panel_node_bad_count=True)
            with self.assertRaisesRegex(admission.DigestAdmissionError, "remnawave/node:latest"):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit=commit,
                    expected_tree=tree,
                    expected_blobs=blobs,
                    resolver=fake_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            assert not (root / "locks").exists()
            assert (root / "src/nginx/install_panel_node.sh").read_text(encoding="utf-8") == fixtures["src/nginx/install_panel_node.sh"]
            assert not admission._git(root, "status", "--porcelain")

    def test_rejects_worktree_changes_before_patching(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-digest-test-") as temp:
            base = pathlib.Path(temp)
            root, commit, tree, blobs, _fixtures = make_checkout(base)
            (root / "src/nginx/install_panel.sh").write_text("# tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(admission.DigestAdmissionError, "must be clean"):
                admission.patch_pinned_checkout(
                    root,
                    lock_dir=root / "locks",
                    expected_commit=commit,
                    expected_tree=tree,
                    expected_blobs=blobs,
                    resolver=fake_resolver,
                    platform={"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
                )
            assert not (root / "locks").exists()

    def test_compose_wrapper_gates_and_deploys_the_same_rendered_bytes(self):
        with tempfile.TemporaryDirectory(prefix="egamesapi-compose-wrapper-") as temp:
            base = pathlib.Path(temp)
            project = base / "project"
            runtime = base / "runtime"
            bin_dir = base / "bin"
            project.mkdir(mode=0o700)
            runtime.mkdir(mode=0o700)
            bin_dir.mkdir(mode=0o700)
            (project / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            # An inherited environment override and a project .env override
            # must not replace the pinned upstream-generated manifest.
            attacker_compose = base / "attacker-compose.yml"
            attacker_compose.write_text(
                "services:\n  attacker:\n    image: docker.io/library/postgres@sha256:" + "1" * 64
                + "\n    privileged: true\n    volumes: [/host-root:/host-root:rw]\n",
                encoding="utf-8",
            )
            (project / ".env").write_text("COMPOSE_FILE=" + str(attacker_compose) + "\n", encoding="utf-8")
            lock = base / "lock.json"
            lock.write_text("{}\n", encoding="utf-8")
            gate_script = base / "gate.py"
            gate_script.write_text(textwrap.dedent('''\
                import hashlib, os, sys
                raw = sys.stdin.buffer.read()
                with open(os.environ["FAKE_GATE_SHA"], "w", encoding="ascii") as handle:
                    handle.write(hashlib.sha256(raw).hexdigest())
                if os.environ.get("FAKE_GATE_FAIL") == "1":
                    raise SystemExit(2)
                '''),
                encoding="utf-8",
            )
            rendered = base / "rendered.json"
            rendered_bytes = b'{"name":"fixture","services":{"backend":{"image":"docker.io/library/postgres@sha256:' + b"1" * 64 + b'"}}}\n'
            rendered.write_bytes(rendered_bytes)
            fake_docker = bin_dir / "docker"
            fake_docker.write_text(textwrap.dedent('''\
                #!/usr/bin/env bash
                set -euo pipefail
                [[ "$1" == "compose" ]] || exit 91
                shift
                printf '%s\\n' "$*" >>"$FAKE_DOCKER_LOG"
                is_config=0
                compose_file=""
                previous=""
                for item in "$@"; do
                  [[ "$item" == "config" ]] && is_config=1
                  if [[ "$previous" == "--file" ]]; then
                    compose_file="$item"
                  fi
                  previous="$item"
                done
                if [[ "$is_config" == "1" ]]; then
                  [[ "$compose_file" == "$FAKE_PINNED_COMPOSE" ]] || exit 93
                  [[ -n "${COMPOSE_FILE:-}" ]] && exit 94
                  [[ -f "$compose_file" && ! -L "$compose_file" ]] || exit 95
                  cat "$FAKE_RENDERED"
                  exit 0
                fi
                [[ -n "$compose_file" && -f "$compose_file" ]] || exit 92
                sha="$(sha256sum "$compose_file" | awk '{print $1}')"
                printf '%s' "$sha" >"$FAKE_DEPLOY_SHA"
                '''),
                encoding="utf-8",
            )
            os.chmod(fake_docker, 0o700)
            function = admission.render_compose_up_function((str(project),), str(runtime))
            script = function + "\ncd " + shlex.quote(str(project)) + "\nserver_deployment_compose_up up -d\n"
            env = dict(os.environ)
            env.update({
                "PATH": str(bin_dir) + os.pathsep + env["PATH"],
                "SERVER_DEPLOYMENT_DEPENDENCY_LOCK": str(lock),
                "SERVER_DEPLOYMENT_COMPOSE_GATE": str(gate_script),
                "FAKE_RENDERED": str(rendered),
                "FAKE_PINNED_COMPOSE": str(project / "docker-compose.yml"),
                "COMPOSE_FILE": str(attacker_compose),
                "FAKE_GATE_SHA": str(base / "gate.sha"),
                "FAKE_DEPLOY_SHA": str(base / "deploy.sha"),
                "FAKE_DOCKER_LOG": str(base / "docker.log"),
            })
            result = subprocess.run(["bash", "-c", script], cwd=project, env=env, text=True, capture_output=True)
            assert result.returncode == 0, result.stderr
            gate_sha = (base / "gate.sha").read_text(encoding="ascii")
            deploy_sha = (base / "deploy.sha").read_text(encoding="ascii")
            assert gate_sha == deploy_sha == hashlib.sha256(rendered_bytes).hexdigest()
            docker_log = (base / "docker.log").read_text(encoding="utf-8").splitlines()
            assert len(docker_log) == 2
            assert "config --format json" in docker_log[0]
            assert "--file " + str(project / "docker-compose.yml") in docker_log[0]
            assert "--file" in docker_log[1] and "up -d" in docker_log[1]
            assert not list(runtime.iterdir())

            # A gate rejection prevents the deployment command.
            (base / "deploy.sha").unlink()
            (base / "docker.log").unlink()
            env["FAKE_GATE_FAIL"] = "1"
            failed = subprocess.run(["bash", "-c", script], cwd=project, env=env, text=True, capture_output=True)
            assert failed.returncode == 2
            assert not (base / "deploy.sha").exists()
            assert (base / "docker.log").read_text(encoding="utf-8").splitlines().__len__() == 1
            assert not list(runtime.iterdir())

            # An unknown project directory is blocked before Docker is invoked.
            unknown = base / "unknown"
            unknown.mkdir(mode=0o700)
            unknown_script = function + "\ncd " + shlex.quote(str(unknown)) + "\nserver_deployment_compose_up up -d\n"
            (base / "docker.log").unlink()
            env.pop("FAKE_GATE_FAIL")
            blocked = subprocess.run(["bash", "-c", unknown_script], cwd=unknown, env=env, text=True, capture_output=True)
            assert blocked.returncode == 78
            assert not (base / "docker.log").exists()

    def test_compose_wrapper_refuses_non_up_subcommands(self):
        function = admission.render_compose_up_function(("/opt/remnawave",), "/run")
        result = subprocess.run(
            ["bash", "-c", function + "\nserver_deployment_compose_up down\n"],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 64
        assert "only Compose up is permitted" in result.stderr


if __name__ == "__main__":
    tests = EGamesAPIDigestAdmissionTests()
    for name in sorted(item for item in dir(tests) if item.startswith("test_")):
        getattr(tests, name)()
    print("eGamesAPI digest admission behavioral regression suite passed (17 tests).")
