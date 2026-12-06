#!/usr/bin/env python3
"""Read-only previews and local preparation for optional Routing & Protection components.

The first integration increment deliberately exposes previews only. It never
PATCHes Subscription Templates or Config Profiles and never applies nftables.
Live apply remains in the component CLIs behind their typed APPLY confirmations.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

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
        report["client_whitelist"]["manifest"] = "PASS"
        report["client_whitelist"]["dlc_commit"] = manifest["dlc"]["commit"]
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
