#!/usr/bin/env python3
"""Read-only previews and local preparation for optional Routing & Protection components.

The first integration increment deliberately exposes previews only. It never
PATCHes Subscription Templates or Config Profiles and never applies nftables.
Live apply remains in the component CLIs behind their typed APPLY confirmations.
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
    DomainSourceError,
    load_source_override,
    parse_domain_source_document_text,
    render_source_document,
    validate_domain_source_document,
    write_source_override,
)
from routing.whitelist.dlc import expand_dlc_tags  # noqa: E402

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
ALLOWED_DLC_REPOSITORY = "https://github.com/v2fly/domain-list-community.git"


class ProtectionManagerError(RuntimeError):
    """Routing & Protection preflight or preview failed."""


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


def ensure_pinned_dlc_checkout(
    repo_dir: str | Path = DEFAULT_DLC_REPO,
    *,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> Path:
    """Clone only the manifest-pinned repository/commit; never reset an existing checkout."""
    manifest = load_source_manifest(manifest_path)
    source = manifest["dlc"]
    if source["repository"] != ALLOWED_DLC_REPOSITORY:
        raise ProtectionManagerError("DLC manifest repository is not the reviewed v2fly source")
    target = Path(repo_dir).expanduser().absolute()
    _reject_symlink_components(target, "DLC checkout")

    if target.exists():
        if not target.is_dir():
            raise ProtectionManagerError(f"DLC checkout path is not a directory: {target}")
        data_dir = verify_dlc_checkout(target, manifest)
        return data_dir

    if shutil.which("git") is None:
        raise ProtectionManagerError("Git is required to fetch the pinned Client Whitelist source")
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
    manifest = load_source_manifest(overrides_path=override_file)
    override, digest = load_source_override(override_file)
    return {
        "mode": "READ_ONLY_DOMAIN_SOURCE_SUMMARY",
        "override_active": override is not None,
        "override_file": str(override_file),
        "override_sha256": digest,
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
    repo_dir: str | Path = DEFAULT_DLC_REPO,
    backup_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate a complete source edit, verify pinned DLC tags and save privately."""
    if confirmed is not True:
        raise ProtectionManagerError("saving domain source changes requires explicit confirmation")
    try:
        validated = validate_domain_source_document(document)
    except DomainSourceError as exc:
        raise ProtectionManagerError(str(exc)) from exc

    base_manifest = load_source_manifest(overrides_path=None)
    data_dir = verify_dlc_checkout(repo_dir, base_manifest)
    try:
        suffix, exact = expand_dlc_tags(validated["dlc"]["tags"], data_dir)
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

    effective = load_source_manifest(overrides_path=target)
    return {
        "mode": "DOMAIN_SOURCE_OVERRIDES_SAVED",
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
    repo_dir: str | Path = DEFAULT_DLC_REPO,
    editor: str | None = None,
    input_fn=input,
) -> dict[str, Any]:
    """Open the Client Whitelist source document in a local editor; SAVE is required."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ProtectionManagerError("domain source editing requires an interactive TTY")

    current_manifest = load_source_manifest(overrides_path=override_file)
    current_document = render_source_document(current_manifest)
    editor_header = (
        "# Runtime Client Whitelist sources. This file is outside the Git repository.\n"
        "# DLC tags must exist at the pinned commit; repository and commit are fixed.\n"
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
            repo_dir=repo_dir,
        )
    finally:
        try:
            temp_path.unlink()
        except OSError:
            pass


def source_preview(
    *,
    repo_dir: str | Path = DEFAULT_DLC_REPO,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> dict[str, Any]:
    manifest = load_source_manifest(manifest_path)
    data_dir = verify_dlc_checkout(repo_dir, manifest)
    expanded = expand_client_whitelist(manifest, data_dir, ru_zone_path=ru_zone)
    return {
        "mode": "READ_ONLY_SOURCE_PREVIEW",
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
    repo_dir: str | Path = DEFAULT_DLC_REPO,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> dict[str, Any]:
    """Write the generated list and provenance sidecar locally; no Panel request is made."""
    manifest = load_source_manifest(manifest_path)
    data_dir = verify_dlc_checkout(repo_dir, manifest)
    expanded = expand_client_whitelist(manifest, data_dir, ru_zone_path=ru_zone)
    digest = write_expansion(output, expanded)
    return {
        "mode": "LOCAL_ARTIFACT_BUILT",
        "output": str(Path(output)),
        "sha256": digest,
        "suffix_domains": len(expanded.suffix_domains),
        "exact_domains": len(expanded.exact_domains),
        "total_domains": expanded.domain_count,
        "ipv4_cidrs": expanded.cidr_count,
        "ru_zone": expanded.source_metadata["ru_zone"],
        "panel_changed": False,
    }


def status_report(
    *,
    repo_dir: str | Path = DEFAULT_DLC_REPO,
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
            "manifest": "BLOCKED",
            "dlc_checkout": "NOT_PREPARED",
            "generated_artifact": "NOT_BUILT",
            "api_credentials": "NOT_CONFIGURED",
        },
        "server_xray_guard": {"source": "BLOCKED", "panel_api_token": "NOT_CONFIGURED"},
        "nftables_guard": {"nft_binary": shutil.which(nft_bin) or "NOT_FOUND"},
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

    repo_path = Path(repo_dir)
    if repo_path.exists():
        try:
            verify_dlc_checkout(repo_path)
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
            "prepare-dlc",
            "client-source-preview",
            "client-build",
            "client-templates-preview",
            "server-guard-preview",
            "nftables-guard-preview",
        ),
    )
    parser.add_argument("--ru-zone", default=str(DEFAULT_RU_ZONE))
    parser.add_argument("--repo-dir", default=str(DEFAULT_DLC_REPO))
    parser.add_argument("--output", default=str(DEFAULT_WHITELIST_OUTPUT))
    parser.add_argument("--whitelist-api-state", default=str(DEFAULT_WHITELIST_API_STATE))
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
        elif args.action == "prepare-dlc":
            manifest = load_source_manifest()
            data_dir = ensure_pinned_dlc_checkout(args.repo_dir)
            result = {
                "mode": "PINNED_DLC_READY",
                "repository": ALLOWED_DLC_REPOSITORY,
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
