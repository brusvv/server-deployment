#!/usr/bin/env python3
"""Read-only previews and local preparation for optional Routing & Protection components.

The first integration increment deliberately exposes previews only. It never
PATCHes Subscription Templates or Config Profiles and never applies nftables.
The unified client-update action explicitly authorizes synchronization of an already-active whitelist; initial enable and disable operations retain their typed confirmations.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from typing import Any

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing import client_protection, client_whitelist_lifecycle  # noqa: E402
from routing.server_guard import (  # noqa: E402
    DEFAULT_SOURCE_FILE as SERVER_GUARD_SOURCE,
    DEFAULT_ZONE_FILE as SERVER_GUARD_ZONE,
    load_guard_source,
    load_ru_zone,
    preview_server_ru_guard,
)
from routing.nft_guard import (  # noqa: E402
    DEFAULT_NFT_BIN,
    inspect_nft_state,
    preview_nft_guard,
)
from routing import extended_plus_journal  # noqa: E402
from routing.whitelist.api import (  # noqa: E402
    DEFAULT_BACKUP_DIR as WHITELIST_BACKUP_DIR,
    DEFAULT_SELECTORS_FILE as WHITELIST_SELECTORS_FILE,
    DEFAULT_SIDECAR_FILE as WHITELIST_SIDECAR_FILE,
    preview_client_whitelist,
)
from routing.whitelist.dlc import (  # noqa: E402
    DEFAULT_MANIFEST,
    DLCExpansionError,
    expand_client_whitelist,
    load_generated_expansion,
    load_source_manifest,
    verify_dlc_checkout,
    write_expansion,
)
from routing.domain_sources import (  # noqa: E402
    DEFAULT_OVERRIDE_FILE as DEFAULT_DOMAIN_SOURCE_FILE,
    write_source_override,
    DomainSourceError,
    load_source_override,
    parse_domain_source_document_text,
    render_source_document,
    validate_domain_source_document,
    write_source_override,
)
from routing.whitelist.dlc import expand_dlc_tags  # noqa: E402
from routing.generation_source import (  # noqa: E402
    GenerationSourceError,
    generation_source_summary,
    prepare_generation_source,
    write_source_selection,
)
from routing.source_provider import (  # noqa: E402
    ROSCOMVPN_REPOSITORY,
    ROSCOMVPN_PROXY_TAGS,
    SourceProviderError,
    checkout_path,
    clear_provider_config,
    provider_summary,
    resolve_remote_commit,
    validate_tags,
    write_provider_config,
)

DEFAULT_RU_ZONE = Path(
    os.environ.get("SD_RU_ZONE_FILE", str(SERVER_GUARD_ZONE))
)
DEFAULT_DLC_REPO = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "sources" / "domain-list-community"
)
DEFAULT_WHITELIST_OUTPUT = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "generated" / "client-whitelist.txt"
)
DEFAULT_WHITELIST_API_STATE = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE
DEFAULT_EXTENDED_PLUS_JOURNAL = (
    Path(os.environ.get("STATE_DIR", str(remnawave_api.DEFAULT_STATE_DIR)))
    / "routing" / "extended-plus-journal.json"
)
ALLOWED_DLC_REPOSITORY = "https://github.com/v2fly/domain-list-community.git"


class ProtectionManagerError(RuntimeError):
    """Routing & Protection preflight or preview failed."""


def _generation_source_details(context: dict[str, Any]) -> dict[str, Any]:
    return {
        key: context.get(key)
        for key in ("source", "label", "repository", "branch", "commit", "snapshot_path")
        if context.get(key) is not None
    }


def _load_generation_manifest(
    *,
    overrides_path: str | Path | None = DEFAULT_DOMAIN_SOURCE_FILE,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load manifest and manual lists from the configured generation source."""
    if Path(manifest_path) == Path(DEFAULT_MANIFEST):
        try:
            context = prepare_generation_source()
        except GenerationSourceError as exc:
            raise ProtectionManagerError(str(exc)) from exc
        selected_manifest = Path(context["manifest_path"])
        repository_root = Path(context["repository_root"])
    else:
        selected_manifest = Path(manifest_path)
        repository_root = selected_manifest.parent.parent.parent.parent
        context = {
            "source": "local", "label": "Локальная копия",
            "repository_root": str(repository_root), "manifest_path": str(selected_manifest),
        }
    manifest = load_source_manifest(
        selected_manifest, overrides_path=overrides_path, repository_root=repository_root,
    )
    manifest["_generation_source"] = _generation_source_details(context)
    return manifest, context


def _reject_symlink_components(path: Path, label: str) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise ProtectionManagerError(f"symlink in {label} path is not allowed: {component}")


def _git(repo_dir: Path, *args: str, timeout: int = 30) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProtectionManagerError(f"Git operation failed: {exc}") from exc
    return result.stdout.strip()


def _active_dlc_repo_dir(manifest: dict[str, Any] | None = None) -> Path:
    effective = manifest or _load_generation_manifest()[0]
    return checkout_path(
        effective.get("_source_provider_id", "v2fly"),
        effective["dlc"]["commit"],
        state_dir=remnawave_api.DEFAULT_STATE_DIR,
    )


def show_domain_source_provider() -> dict[str, Any]:
    """Read-only active-provider report."""
    manifest, generation_context = _load_generation_manifest()
    return {
        "mode": "READ_ONLY_DOMAIN_SOURCE_PROVIDER",
        **provider_summary(),
        "generation_source": _generation_source_details(generation_context),
        "checkout": str(_active_dlc_repo_dir(manifest)),
        "tracked_manifest_changed": False,
        "panel_changed": False,
        "firewall_changed": False,
    }


def select_domain_source_provider(*, input_fn=input) -> dict[str, Any]:
    """Interactively select the pinned v2fly, RoscomVPN or a custom GitHub source."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ProtectionManagerError("domain source provider selection requires an interactive TTY")

    current_override, _ = load_source_override()
    previous_domains = (
        list(current_override["client_whitelist"]["extra_domains"])
        if current_override else None
    )
    previous_cidrs = (
        list(current_override["client_whitelist"]["extra_cidrs"])
        if current_override else None
    )

    print("\\nClient Whitelist domain source provider:")
    print("  1. v2fly/domain-list-community (default, manifest-pinned)")
    print("  2. RoscomVPN Geosite (proxy-oriented categories)")
    print("  3. Custom GitHub repository (data/<tag> files)")
    print("  0. Cancel")
    choice = input_fn("Provider [1/2/3/0]: ").strip()
    if choice == "0":
        return {"mode": "CANCELLED", "provider_changed": False}
    if choice not in {"1", "2", "3"}:
        raise ProtectionManagerError("Invalid source provider selection")

    provider_id = "v2fly"
    tags: list[str] = []
    repository = ""
    ref = ""
    if choice == "2":
        print("\\nRoscomVPN proxy-compatible domain categories:")
        for index, tag in enumerate(ROSCOMVPN_PROXY_TAGS, start=1):
            print(f"  {index}. {tag}")
        print("  Use comma-separated numbers; press Enter for YouTube, Google Play and Telegram.")
        raw = input_fn("Categories [1,2,3]: ").strip() or "1,2,3"
        try:
            indices = [int(item.strip()) for item in raw.split(",")]
        except ValueError:
            raise ProtectionManagerError("Categories must be comma-separated numbers") from None
        if not indices or any(index < 1 or index > len(ROSCOMVPN_PROXY_TAGS) for index in indices):
            raise ProtectionManagerError("A RoscomVPN category number is out of range")
        tags = list(dict.fromkeys(ROSCOMVPN_PROXY_TAGS[index - 1] for index in indices))
        repository = ROSCOMVPN_REPOSITORY
        ref = "master"
        provider_id = "roscomvpn-geosite"
    elif choice == "3":
        from routing.source_provider import normalize_github_repository, normalize_ref
        repository = input_fn("GitHub repository URL [https://github.com/brusvv/routing-sources]: ").strip()
        repository = normalize_github_repository(repository or "https://github.com/brusvv/routing-sources")
        ref = normalize_ref(input_fn("Branch or tag [main]: ").strip() or "main")
        raw_tags = input_fn("List tags/categories separated by commas: ").strip()
        tags = validate_tags([item.strip() for item in raw_tags.split(",") if item.strip()])
        provider_id = "custom"

    try:
        if provider_id == "v2fly":
            clear_provider_config()
            base_manifest = load_source_manifest(overrides_path=None)
            tags = list(base_manifest["dlc"]["tags"])
            repository = base_manifest["dlc"]["repository"]
            ref = base_manifest["dlc"]["release"]
            commit = base_manifest["dlc"]["commit"]
        else:
            commit = resolve_remote_commit(repository, ref)
            write_provider_config({
                "schema_version": 1,
                "provider_id": provider_id,
                "repository": repository,
                "ref": ref,
                "commit": commit,
                "tags": tags,
            })
            base_manifest = load_source_manifest(overrides_path=None)
    except (SourceProviderError, DLCExpansionError) as exc:
        raise ProtectionManagerError(str(exc)) from exc

    domains = previous_domains if previous_domains is not None else list(base_manifest["client_whitelist"]["extra_domains"])
    cidrs = previous_cidrs if previous_cidrs is not None else list(base_manifest["client_whitelist"]["extra_cidrs"])
    try:
        digest = write_source_override({
            "schema_version": 1,
            "dlc": {"tags": tags},
            "client_whitelist": {
                "extra_domains": domains,
                "extra_cidrs": cidrs,
            },
        })
        effective = load_source_manifest()
    except Exception as exc:
        raise ProtectionManagerError(f"Could not save selected domain source provider: {exc}") from exc

    return {
        "mode": "DOMAIN_SOURCE_PROVIDER_SELECTED",
        "provider_id": effective.get("_source_provider_id", "v2fly"),
        "repository": effective["dlc"]["repository"],
        "ref": ref,
        "commit": effective["dlc"]["commit"],
        "tags": effective["dlc"]["tags"],
        "domain_source_override_sha256": digest,
        "checkout": str(_active_dlc_repo_dir(effective)),
        "prepare_required": True,
        "generated_artifact_must_be_rebuilt": True,
        "panel_changed": False,
        "firewall_changed": False,
    }


def ensure_pinned_dlc_checkout(
    repo_dir: str | Path | None = None,
    *,
    manifest_path: str | Path = DEFAULT_MANIFEST,
    repository_root: str | Path | None = None,
) -> Path:
    """Prepare the exact manifest pin; safely fast-forward only a clean verified checkout."""
    manifest = load_source_manifest(manifest_path, repository_root=repository_root)
    source = manifest["dlc"]
    target = Path(repo_dir or _active_dlc_repo_dir(manifest)).expanduser().absolute()
    _reject_symlink_components(target, "DLC checkout")

    if shutil.which("git") is None:
        raise ProtectionManagerError("Git is required to fetch the pinned Client Whitelist source")

    def git(*args: str, timeout: int = 30, check: bool = True):
        try:
            return subprocess.run(
                ["git", "-C", str(target), *args],
                check=check,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProtectionManagerError(f"could not inspect or update DLC checkout: {exc}") from exc

    if target.exists():
        if not target.is_dir():
            raise ProtectionManagerError(f"DLC checkout path is not a directory: {target}")
        try:
            return verify_dlc_checkout(target, manifest)
        except DLCExpansionError as verify_error:
            if "DLC checkout commit mismatch:" not in str(verify_error):
                raise
        status = git("status", "--porcelain", "--untracked-files=all").stdout.strip()
        if status:
            raise ProtectionManagerError(
                "DLC checkout has local modifications or untracked files; refusing to update it"
            )
        remote = git("remote", "get-url", "origin").stdout.strip().removesuffix(".git").rstrip("/")
        expected_remote = source["repository"].removesuffix(".git").rstrip("/")
        allowed_remotes = {expected_remote}
        if expected_remote == "https://github.com/v2fly/domain-list-community":
            allowed_remotes.update({
                "git@github.com:v2fly/domain-list-community",
                "ssh://git@github.com/v2fly/domain-list-community",
            })
        if remote not in allowed_remotes:
            raise ProtectionManagerError(
                "existing DLC checkout origin does not match the active source provider; refusing to modify it"
            )
        current_commit = git("rev-parse", "--verify", "HEAD").stdout.strip()
        if current_commit == source["commit"]:
            return verify_dlc_checkout(target, manifest)

        ancestor = git(
            "merge-base", "--is-ancestor", current_commit, source["commit"],
            check=False,
        )
        if ancestor.returncode != 0:
            raise ProtectionManagerError(
                "new pinned DLC commit is not a fast-forward from the existing checkout; "
                "manual reconciliation is required"
            )
        try:
            git("fetch", "--quiet", "origin", source["commit"], timeout=300)
            fetched = git("rev-parse", "--verify", source["commit"] + "^{commit}").stdout.strip()
            if fetched != source["commit"]:
                raise ProtectionManagerError("fetched DLC object does not match the manifest pin")
            git("checkout", "--quiet", "--detach", source["commit"], timeout=120)
            return verify_dlc_checkout(target, manifest)
        except Exception as exc:
            # Checkout is allowed only after a clean-tree and fast-forward check.
            # Restore the previous detached commit if any later verification fails.
            try:
                git("checkout", "--quiet", "--detach", current_commit, timeout=120)
            except Exception as rollback_exc:
                raise ProtectionManagerError(
                    f"DLC pin update failed ({exc}) and previous checkout restore failed ({rollback_exc})"
                ) from exc
            if isinstance(exc, ProtectionManagerError):
                raise
            raise ProtectionManagerError(f"could not advance the clean DLC checkout: {exc}") from exc

    parent = target.parent
    _reject_symlink_components(parent, "DLC checkout parent")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    cloned = False
    try:
        subprocess.run(
            [
                "git", "clone", "--filter=blob:none", "--no-checkout", "--no-tags",
                source["repository"], str(target),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
        cloned = True
        subprocess.run(
            ["git", "-C", str(target), "checkout", "--detach", source["commit"]],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        )
        return verify_dlc_checkout(target, manifest)
    except Exception as exc:
        # Remove only a checkout created by this invocation. Never clean or
        # reset a pre-existing operator directory.
        if cloned and target.is_dir() and not target.is_symlink():
            try:
                shutil.rmtree(target)
            except OSError:
                pass
        if isinstance(exc, ProtectionManagerError):
            raise
        raise ProtectionManagerError(
            f"could not fetch/verify the pinned DLC commit {source['commit']}: {exc}"
        ) from exc



def domain_source_summary(
    *,
    override_file: str | Path = DEFAULT_DOMAIN_SOURCE_FILE,
) -> dict[str, Any]:
    """Show the active Client Whitelist domain sources without changing state."""
    manifest, generation_context = _load_generation_manifest(overrides_path=override_file)
    override, digest = load_source_override(override_file)
    return {
        "mode": "READ_ONLY_DOMAIN_SOURCE_SUMMARY",
        "override_active": override is not None,
        "override_file": str(override_file),
        "override_sha256": digest,
        "generation_source": _generation_source_details(generation_context),
        "provider": provider_summary(),
        "checkout": str(_active_dlc_repo_dir(manifest)),
        "base_manifest": str(DEFAULT_MANIFEST),
        "dlc": {
            "repository": manifest["dlc"]["repository"],
            "release": manifest["dlc"]["release"],
            "commit": manifest["dlc"]["commit"],
            "tags_count": len(manifest["dlc"]["tags"]),
            "tags": list(manifest["dlc"]["tags"]),
        },
        "client_whitelist": {
            "extra_domains_count": len(manifest["client_whitelist"]["extra_domains"]),
            "extra_domains": list(manifest["client_whitelist"]["extra_domains"]),
            "extra_cidrs_count": len(manifest["client_whitelist"]["extra_cidrs"]),
            "extra_cidrs": list(manifest["client_whitelist"]["extra_cidrs"]),
        },
        "tracked_manifest_changed": False,
        "panel_changed": False,
        "firewall_changed": False,
    }


def _backup_domain_source_file(
    source: Path,
    *,
    backup_dir: str | Path,
) -> Path:
    _reject_symlink_components(source, "domain source override")
    if not source.is_file():
        raise ProtectionManagerError(f"domain source override is not a regular file: {source}")
    info = source.stat()
    if info.st_size > 256 * 1024:
        raise ProtectionManagerError("domain source override exceeds 256 KiB")
    raw = source.read_bytes()
    target_dir = Path(backup_dir).expanduser().absolute()
    _reject_symlink_components(target_dir, "domain source backup")
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = target_dir / f"client-whitelist-sources-{stamp}.yaml"
    sequence = 1
    while target.exists():
        target = target_dir / f"client-whitelist-sources-{stamp}-{sequence}.yaml"
        sequence += 1
    descriptor, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(target_dir))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def save_domain_source_overrides(
    document: dict[str, Any],
    *,
    confirmed: bool = False,
    override_file: str | Path = DEFAULT_DOMAIN_SOURCE_FILE,
    repo_dir: str | Path | None = None,
    backup_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a complete source edit, verify pinned DLC tags and save privately."""
    if confirmed is not True:
        raise ProtectionManagerError("saving domain source changes requires explicit confirmation")
    try:
        validated = validate_domain_source_document(document)
    except DomainSourceError as exc:
        raise ProtectionManagerError(str(exc)) from exc

    base_manifest, generation_context = _load_generation_manifest(overrides_path=None)
    selected_repo = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(base_manifest)
    data_dir = verify_dlc_checkout(selected_repo, base_manifest)
    try:
        suffix, exact = expand_dlc_tags(
            validated["dlc"]["tags"], data_dir,
            reject_unsupported=base_manifest.get("_source_provider_id", "v2fly") != "v2fly",
        )
    except DLCExpansionError as exc:
        raise ProtectionManagerError(f"DLC tag validation failed: {exc}") from exc
    if not suffix and not exact:
        raise ProtectionManagerError("selected DLC tags produced no domains")

    target = Path(override_file).expanduser().absolute()
    _reject_symlink_components(target, "domain source override")
    old_override, old_digest = load_source_override(target)
    canonical_before = (
        yaml.safe_dump(old_override, allow_unicode=True, sort_keys=False)
        if old_override is not None else None
    )
    canonical_after = yaml.safe_dump(validated, allow_unicode=True, sort_keys=False)
    if canonical_before == canonical_after:
        return {
            "mode": "NO_CHANGE",
            "override_file": str(target),
            "override_sha256": old_digest,
            "backup": None,
            "changes_saved": False,
        }

    backup = None
    if target.exists():
        chosen_backup_dir = backup_dir or (
            remnawave_api.DEFAULT_STATE_DIR / "routing" / "backups" / "domain-sources"
        )
        backup = _backup_domain_source_file(target, backup_dir=chosen_backup_dir)

    try:
        digest = write_source_override(validated, path=target)
    except DomainSourceError as exc:
        raise ProtectionManagerError(f"could not save domain source overrides: {exc}") from exc

    effective, _ = _load_generation_manifest(overrides_path=target)
    return {
        "mode": "DOMAIN_SOURCE_OVERRIDES_SAVED",
        "generation_source": _generation_source_details(generation_context),
        "override_file": str(target),
        "override_sha256": digest,
        "backup": str(backup) if backup else None,
        "dlc_tags": len(effective["dlc"]["tags"]),
        "extra_domains": len(effective["client_whitelist"]["extra_domains"]),
        "extra_cidrs": len(effective["client_whitelist"]["extra_cidrs"]),
        "dlc_suffix_domains_preview": len(suffix),
        "dlc_exact_domains_preview": len(exact),
        "generated_artifact_must_be_rebuilt": True,
        "panel_changed": False,
        "firewall_changed": False,
    }


def edit_domain_source_overrides(
    *,
    override_file: str | Path = DEFAULT_DOMAIN_SOURCE_FILE,
    repo_dir: str | Path | None = None,
    editor: str | None = None,
    input_fn=input,
) -> dict[str, Any]:
    """Open the Client Whitelist source document in a local editor; SAVE is required."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ProtectionManagerError("domain source editing requires an interactive TTY")

    current_manifest, _ = _load_generation_manifest(overrides_path=override_file)
    selected_repo = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(current_manifest)
    current_document = render_source_document(current_manifest)
    editor_header = (
        "# Runtime Client Whitelist sources. This file is outside the Git repository.\n"
        "# DLC tags must exist at the active provider commit; change providers from the manager menu.\n"
        "# extra_domains accepts bare/domain: suffix rules and full: exact-host rules.\n"
        "# extra_cidrs accepts IPv4 CIDRs only; RU-zone overlap is checked before generation.\n"
        "# Save in the editor, return here, review the diff, then type SAVE to persist.\n\n"
    )
    before_text = editor_header + yaml.safe_dump(
        current_document, allow_unicode=True, sort_keys=False, default_flow_style=False
    )
    staging_dir = remnawave_api.DEFAULT_STATE_DIR / "routing" / "staging"
    _reject_symlink_components(staging_dir, "domain source editor staging")
    staging_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(staging_dir, 0o700)
    descriptor, temporary = tempfile.mkstemp(
        prefix="client-whitelist-sources.", suffix=".yaml", dir=str(staging_dir)
    )
    temp_path = Path(temporary)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(before_text)
            stream.flush()
            os.fsync(stream.fileno())

        selected_editor = editor or os.environ.get("VISUAL") or os.environ.get("EDITOR")
        if selected_editor:
            command = shlex.split(selected_editor)
        elif shutil.which("nano"):
            command = ["nano"]
        elif shutil.which("vi"):
            command = ["vi"]
        else:
            raise ProtectionManagerError("no text editor found; set EDITOR or install nano")
        if not command or shutil.which(command[0]) is None:
            raise ProtectionManagerError(f"editor executable not found: {command[0] if command else ''}")
        try:
            result = subprocess.run([*command, str(temp_path)], check=False)
        except OSError as exc:
            raise ProtectionManagerError(f"could not start text editor: {exc}") from exc
        if result.returncode != 0:
            raise ProtectionManagerError(f"text editor exited with status {result.returncode}")

        try:
            document = parse_domain_source_document_text(temp_path.read_bytes())
        except (OSError, DomainSourceError) as exc:
            raise ProtectionManagerError(f"edited domain source document is invalid: {exc}") from exc
        after_text = editor_header + yaml.safe_dump(
            document, allow_unicode=True, sort_keys=False, default_flow_style=False
        )
        if after_text == before_text:
            return {
                "mode": "NO_CHANGE",
                "override_file": str(override_file),
                "changes_saved": False,
            }

        diff = difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            fromfile="current-sources",
            tofile="edited-sources",
            lineterm="",
        )
        print("\n".join(diff))
        if os.environ.get("SD_LANGUAGE") == "ru":
            print(
                "\nРедактируются только источники Client Whitelist: DLC-теги, "
                "дополнительные домены и IPv4 CIDR. Закреплённый репозиторий и commit не меняются."
            )
            answer = input_fn("Введите SAVE для сохранения изменений: ").strip()
        else:
            print(
                "\nThe editor changes only Client Whitelist domain sources (DLC tags, "
                "extra domains and IPv4 CIDRs). The pinned repository/commit is unchanged."
            )
            answer = input_fn("Type SAVE to persist these source changes: ").strip()
        if answer != "SAVE":
            return {
                "mode": "CANCELLED",
                "override_file": str(override_file),
                "changes_saved": False,
                "panel_changed": False,
                "firewall_changed": False,
            }
        return save_domain_source_overrides(
            document,
            confirmed=True,
            override_file=override_file,
            repo_dir=selected_repo,
        )
    finally:
        try:
            temp_path.unlink()
        except OSError:
            pass


def source_preview(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> dict[str, Any]:
    manifest, generation_context = _load_generation_manifest(manifest_path=manifest_path)
    selected_repo = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(manifest)
    data_dir = verify_dlc_checkout(selected_repo, manifest)
    expanded = expand_client_whitelist(manifest, data_dir, ru_zone_path=ru_zone)
    return {
        "mode": "READ_ONLY_SOURCE_PREVIEW",
        "generation_source": _generation_source_details(generation_context),
        "dlc_release": manifest["dlc"]["release"],
        "dlc_commit": manifest["dlc"]["commit"],
        "suffix_domains": len(expanded.suffix_domains),
        "exact_domains": len(expanded.exact_domains),
        "total_domains": expanded.domain_count,
        "ipv4_cidrs": expanded.cidr_count,
        "ru_zone": expanded.source_metadata["ru_zone"],
        "output_would_be": str(Path(DEFAULT_WHITELIST_OUTPUT)),
        "panel_changed": False,
    }


def build_whitelist_artifact(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> dict[str, Any]:
    """Write the generated list and provenance sidecar locally; no Panel request is made."""
    manifest, generation_context = _load_generation_manifest(manifest_path=manifest_path)
    selected_repo = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(manifest)
    data_dir = verify_dlc_checkout(selected_repo, manifest)
    expanded = expand_client_whitelist(
        manifest,
        data_dir,
        ru_zone_path=ru_zone,
        pinned_checkout_verified=True,
    )
    digest = write_expansion(output, expanded)
    return {
        "mode": "LOCAL_ARTIFACT_BUILT",
        "generation_source": _generation_source_details(generation_context),
        "output": str(Path(output)),
        "sha256": digest,
        "suffix_domains": len(expanded.suffix_domains),
        "exact_domains": len(expanded.exact_domains),
        "total_domains": expanded.domain_count,
        "ipv4_cidrs": expanded.cidr_count,
        "ru_zone": expanded.source_metadata["ru_zone"],
        "panel_changed": False,
    }



def update_whitelist_and_templates(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    confirm_fn: Any = None,
) -> dict[str, Any]:
    """Build the current source artifact and synchronize templates when Whitelist is ACTIVE."""
    artifact = build_whitelist_artifact(
        repo_dir=repo_dir,
        ru_zone=ru_zone,
        output=output,
    )
    try:
        template_sync = client_protection.sync_active_client_whitelist(
            output,
            client_whitelist_state_file=whitelist_api_state,
            lifecycle_state_file=lifecycle_state_file,
            confirm_fn=confirm_fn,
        )
    except Exception as exc:
        try:
            lifecycle_status = client_whitelist_lifecycle.status(
                lifecycle_state_file
            ).get("status", "UNKNOWN")
        except Exception:
            lifecycle_status = "UNKNOWN"
        template_sync = {
            "mode": "FAILED",
            "status": lifecycle_status,
            "error": str(exc),
            "panel_changed": False if lifecycle_status == "ACTIVE" else None,
        }
    failed = template_sync.get("mode") == "FAILED"
    return {
        "mode": (
            "TEMPLATE_SYNC_FAILED" if failed else
            "CLIENT_WHITELIST_UPDATED_AND_TEMPLATES_SYNCED"
            if template_sync.get("mode") == "SYNCHRONIZED"
            else "CLIENT_WHITELIST_BUILT"
        ),
        "artifact": artifact,
        "template_sync": template_sync,
        "panel_changed": template_sync.get("panel_changed"),
        "firewall_changed": False,
        "follow_up": (
            "Resolve the Client Whitelist/lifecycle issue and rerun client-update."
            if failed else None
        ),
    }

def status_report(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    nft_bin: str = DEFAULT_NFT_BIN,
) -> dict[str, Any]:
    """Read-only local status; does not contact the Panel or change host state."""
    report: dict[str, Any] = {
        "mode": "READ_ONLY_STATUS",
        "ru_zone": {"path": str(ru_zone), "status": "BLOCKED"},
        "client_whitelist": {
            "generation_source": generation_source_summary(),
            "manifest": "BLOCKED",
            "dlc_checkout": "NOT_PREPARED",
            "generated_artifact": "NOT_BUILT",
            "api_credentials": "NOT_CONFIGURED",
        },
        "server_xray_guard": {"source": "BLOCKED", "panel_api_token": "NOT_CONFIGURED"},
        "nftables_guard": {"nft_binary": shutil.which(nft_bin) or "NOT_FOUND"},
    }
    journal_path = DEFAULT_EXTENDED_PLUS_JOURNAL
    if journal_path.is_symlink():
        report["extended_plus_journal"] = {
            "status": "BLOCKED",
            "message": "journal path is a symlink",
        }
    elif not journal_path.exists():
        report["extended_plus_journal"] = {
            "status": "NOT_RECORDED",
            "path": str(journal_path),
        }
    else:
        try:
            journal_data = extended_plus_journal.status(journal_path)
            latest = journal_data["runs"][-1] if journal_data["runs"] else None
            unresolved = [
                {
                    "run_id": item["run_id"],
                    "profile": item["profile"],
                    "status": item["status"],
                    "updated_at": item["updated_at"],
                }
                for item in journal_data["runs"]
                if item.get("status") not in extended_plus_journal.TERMINAL
            ]
            journal_status = (
                "RECOVERY_REQUIRED"
                if any(item["status"] == "RECOVERY_REQUIRED" for item in unresolved)
                else "IN_PROGRESS" if unresolved
                else latest["status"] if latest else "EMPTY"
            )
            report["extended_plus_journal"] = {
                "status": journal_status,
                "path": str(journal_path),
                "unresolved_runs": unresolved,
                "latest_run": (
                    {
                        "run_id": latest["run_id"],
                        "profile": latest["profile"],
                        "started_at": latest["started_at"],
                        "updated_at": latest["updated_at"],
                        "components": latest["components"],
                        "recovery_reason": latest.get("recovery_reason"),
                        "recovery_note": latest.get("recovery_note"),
                        "reconciled_at": latest.get("reconciled_at"),
                    } if latest else None
                ),
                "retained_runs": len(journal_data["runs"]),
            }
        except (extended_plus_journal.JournalError, OSError) as exc:
            report["extended_plus_journal"] = {
                "status": "ERROR",
                "path": str(journal_path),
                "message": str(exc),
            }

    try:
        zone = load_ru_zone(ru_zone)
        report["ru_zone"] = {
            "path": str(ru_zone),
            "status": "PASS",
            "sha256": zone.sha256,
            "records": zone.raw_record_count,
            "unique_ipv4_networks": zone.unique_network_count,
            "coverage": "IPv4 only",
        }
    except Exception as exc:
        report["ru_zone"]["message"] = str(exc)

    try:
        manifest = load_source_manifest()
        override, override_sha = load_source_override()
        report["client_whitelist"]["manifest"] = "PASS"
        report["client_whitelist"]["dlc_commit"] = manifest["dlc"]["commit"]
        report["client_whitelist"]["source_provider"] = provider_summary()
        report["client_whitelist"]["domain_sources"] = {
            "override_active": override is not None,
            "override_file": str(DEFAULT_DOMAIN_SOURCE_FILE),
            "override_sha256": override_sha,
            "dlc_tags": len(manifest["dlc"]["tags"]),
            "extra_domains": len(manifest["client_whitelist"]["extra_domains"]),
            "extra_cidrs": len(manifest["client_whitelist"]["extra_cidrs"]),
        }
    except Exception as exc:
        report["client_whitelist"]["manifest"] = "FAILED"
        report["client_whitelist"]["manifest_message"] = str(exc)

    try:
        active_manifest = load_source_manifest()
        repo_path = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(active_manifest)
    except Exception:
        repo_path = Path(repo_dir) if repo_dir is not None else DEFAULT_DLC_REPO
        active_manifest = None
    if repo_path.exists():
        try:
            if active_manifest is None:
                raise ProtectionManagerError("active source provider manifest is unavailable")
            verify_dlc_checkout(repo_path, active_manifest)
            report["client_whitelist"]["dlc_checkout"] = "PASS"
        except Exception as exc:
            report["client_whitelist"]["dlc_checkout"] = "BLOCKED"
            report["client_whitelist"]["dlc_message"] = str(exc)

    try:
        expanded = load_generated_expansion(output)
        report["client_whitelist"]["generated_artifact"] = {
            "status": "PASS",
            "suffix_domains": expanded.domain_count - len(expanded.exact_domains),
            "exact_domains": len(expanded.exact_domains),
            "ipv4_cidrs": expanded.cidr_count,
        }
    except Exception as exc:
        report["client_whitelist"]["generated_artifact"] = {
            "status": "NOT_READY",
            "message": str(exc),
        }

    try:
        config = remnawave_api.read_config(whitelist_api_state)
        if (
            config.get("tokenSource") == "server-deployment"
            and "subscription-templates" in (config.get("consumers") or [])
            and all(scope in (config.get("scopes") or []) for scope in (
                "subscription-template:list",
                "subscription-template:get",
                "subscription-template:update",
            ))
        ):
            report["client_whitelist"]["api_credentials"] = {
                "status": "PRESENT",
                "scopes": config["scopes"],
                "token_value": "not displayed",
            }
        elif config:
            report["client_whitelist"]["api_credentials"] = {
                "status": "BLOCKED",
                "message": "A dedicated Client Whitelist API token with exact Subscription Template scopes is required.",
            }
    except Exception as exc:
        report["client_whitelist"]["api_credentials"] = {
            "status": "FAILED",
            "message": str(exc),
        }

    try:
        load_guard_source()
        report["server_xray_guard"]["source"] = "PASS"
    except Exception as exc:
        report["server_xray_guard"]["source"] = "FAILED"
        report["server_xray_guard"]["source_message"] = str(exc)

    try:
        api_config = remnawave_api.read_config()
        if (
            api_config.get("tokenSource") == "server-deployment"
            and "config-profiles" in (api_config.get("consumers") or ["config-profiles"])
        ):
            report["server_xray_guard"]["panel_api_token"] = {
                "status": "PRESENT",
                "consumers": api_config.get("consumers") or ["config-profiles"],
                "scopes": api_config.get("scopes", []),
                "token_value": "not displayed",
            }
        elif api_config:
            report["server_xray_guard"]["panel_api_token"] = {
                "status": "BLOCKED",
                "message": "A dedicated Config Profiles token is required for Server Guard.",
            }
    except Exception as exc:
        report["server_xray_guard"]["panel_api_token"] = "FAILED"
        report["server_xray_guard"]["token_message"] = str(exc)

    if shutil.which(nft_bin):
        try:
            nft_state = inspect_nft_state(nft_bin=nft_bin)
            report["nftables_guard"].update({
                "status": "PASS",
                "table_exists": nft_state.table_exists,
                "table_owned": nft_state.table_owned,
                "rules_file_exists": nft_state.rules_file_exists,
                "hook_file_exists": nft_state.hook_file_exists,
                "ipv6_policy": "not managed",
            })
        except Exception as exc:
            report["nftables_guard"].update({"status": "BLOCKED", "message": str(exc)})
    else:
        report["nftables_guard"]["status"] = "BLOCKED"
        report["nftables_guard"]["message"] = f"nft binary not found: {nft_bin}"
    return report


def print_json(result: dict[str, Any]) -> None:
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "status",
            "sources-show",
            "sources-edit",
            "source-provider-show",
            "source-provider-select",
            "generation-source-show",
            "generation-source-set",
            "prepare-dlc",
            "client-source-preview",
            "client-build",
            "client-update",
            "client-reconcile-state",
            "client-templates-preview",
            "server-guard-preview",
            "nftables-guard-preview",
        ),
    )
    parser.add_argument("generation_source", nargs="?", choices=("github", "local"))
    parser.add_argument("--ru-zone", default=str(DEFAULT_RU_ZONE))
    parser.add_argument("--repo-dir", default=None)
    parser.add_argument("--output", default=str(DEFAULT_WHITELIST_OUTPUT))
    parser.add_argument("--whitelist-api-state", default=str(DEFAULT_WHITELIST_API_STATE))
    parser.add_argument("--lifecycle-state", default=str(client_whitelist_lifecycle.DEFAULT_STATE_FILE))
    parser.add_argument("--profile-name")
    parser.add_argument("--nft-bin", default=DEFAULT_NFT_BIN)
    args = parser.parse_args(argv)
    try:
        if args.action == "status":
            result = status_report(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
                output=args.output,
                whitelist_api_state=args.whitelist_api_state,
                nft_bin=args.nft_bin,
            )
        elif args.action == "sources-show":
            result = domain_source_summary()
        elif args.action == "sources-edit":
            result = edit_domain_source_overrides()
        elif args.action == "source-provider-show":
            result = show_domain_source_provider()
        elif args.action == "source-provider-select":
            result = select_domain_source_provider()
        elif args.action == "generation-source-show":
            result = generation_source_summary()
        elif args.action == "generation-source-set":
            if not args.generation_source:
                raise ProtectionManagerError("generation-source-set requires github or local")
            write_source_selection(args.generation_source)
            result = generation_source_summary()
        elif args.action == "prepare-dlc":
            manifest, generation_context = _load_generation_manifest()
            data_dir = ensure_pinned_dlc_checkout(
                args.repo_dir, manifest_path=generation_context["manifest_path"],
                repository_root=generation_context["repository_root"],
            )
            result = {
                "mode": "PINNED_DLC_READY",
                "generation_source": _generation_source_details(generation_context),
                "provider_id": manifest.get("_source_provider_id", "v2fly"),
                "repository": manifest["dlc"]["repository"],
                "commit": manifest["dlc"]["commit"],
                "data_dir": str(data_dir),
                "panel_changed": False,
            }
        elif args.action == "client-source-preview":
            result = source_preview(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
            )
        elif args.action == "client-build":
            result = build_whitelist_artifact(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
                output=args.output,
            )
        elif args.action == "client-update":
            # Selecting this explicit update action is the operator's authorization.
            # The lifecycle manager still performs all preflight, backup, read-back
            # and rollback checks; no second APPLY command is required.
            result = update_whitelist_and_templates(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
                output=args.output,
                whitelist_api_state=args.whitelist_api_state,
                lifecycle_state_file=args.lifecycle_state,
            )
            print_json(result)
            if result.get("template_sync", {}).get("mode") == "FAILED":
                return 1
            return 0
        elif args.action == "client-reconcile-state":
            preview = client_whitelist_lifecycle.preview_managed_state_reconcile(
                client_whitelist_state_file=args.whitelist_api_state,
                state_file=args.lifecycle_state,
            )
            print_json(preview)
            if preview.get("status") == "NO_CHANGE":
                return 0
            if preview.get("status") != "READY":
                return 1
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError(
                    "client-reconcile-state requires an interactive TTY for explicit confirmation"
                )
            if os.environ.get("SD_LANGUAGE") == "ru":
                print(
                    "\nОперация изменит только локальное состояние Lifecycle. "
                    "Шаблоны Remnawave, sidecar Sing-box и nftables не изменяются. "
                    "Исходная конфигурация до включения Whitelist сохраняется."
                )
                answer = input(
                    "Введите RECONCILE, чтобы принять проверенные текущие правила Whitelist: "
                ).strip()
            else:
                print(
                    "\nThis operation updates only the local Lifecycle checkpoint. "
                    "It does not PATCH Remnawave templates, modify the Sing-box sidecar, "
                    "or change nftables. The original pre-enable template baseline is preserved."
                )
                answer = input(
                    "Type RECONCILE to adopt the verified current Client Whitelist rules: "
                ).strip()
            if answer != "RECONCILE":
                print_json({
                    "mode": "CANCELLED",
                    "status": "ACTIVE",
                    "panel_changed": False,
                    "firewall_changed": False,
                })
                return 130
            result = client_whitelist_lifecycle.reconcile_managed_state(
                confirmed=True,
                expected_state_sha256=preview["state_sha256"],
                expected_reconcile_sha256=preview["reconcile_sha256"],
                client_whitelist_state_file=args.whitelist_api_state,
                state_file=args.lifecycle_state,
            )
            print_json(result)
            return 0
        elif args.action == "client-templates-preview":
            result = preview_client_whitelist(
                args.output,
                state_file=args.whitelist_api_state,
                selectors_file=WHITELIST_SELECTORS_FILE,
                sidecar_file=WHITELIST_SIDECAR_FILE,
            )
        elif args.action == "server-guard-preview":
            if not args.profile_name:
                raise ProtectionManagerError("--profile-name is required for Server Guard preview")
            result = preview_server_ru_guard(
                args.profile_name,
                args.ru_zone,
            )
        else:
            result = preview_nft_guard(
                args.ru_zone,
                nft_bin=args.nft_bin,
            )
        print_json(result)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
