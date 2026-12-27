"""Command line entrypoint for pinned DLC expansion (orchestration layer)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from routing.whitelist.dlc import (
    DEFAULT_MANIFEST,
    DLCExpansionError,
    RoutingDataError,
    _operator_text,
    expand_client_whitelist,
    load_source_manifest,
    verify_dlc_checkout,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Pinned DLC expansion for Client Whitelist. Reads a verified local checkout and never calls Remnawave.",
        "Расширение Client Whitelist по закреплённым категориям DLC. Использует проверенную локальную копию и не обращается к Remnawave.",
    ))
    parser.add_argument("--repo-dir", required=True, help=_operator_text(
        "local pinned DLC Git checkout",
        "локальная закреплённая копия DLC в Git",
    ))
    parser.add_argument("--output", required=True, help=_operator_text(
        "generated list path (outside the tracked source tree)",
        "путь к сгенерированному списку (вне отслеживаемого дерева исходников)",
    ))
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help=_operator_text(
        "source manifest path",
        "путь к манифесту источника",
    ))
    parser.add_argument(
        "--ru-zone",
        required=True,
        help=_operator_text(
            "validated IPv4 IPdeny ru.zone snapshot; all proxy CIDRs are checked against it",
            "проверенный IPv4-снимок IPdeny ru.zone; все прокси-CIDR сверяются с ним",
        ),
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--dry-run", action="store_true")
    action.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.apply:
            # The standalone writer is a legacy low-level entrypoint. Route
            # publication through the same ordered resource lease as the
            # candidate-backed manager so it cannot race preview/apply or a
            # source promotion. A build-only write is refused while the
            # Panel lifecycle is ACTIVE.
            from routing.protection_manager import build_whitelist_artifact

            result = build_whitelist_artifact(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
                output=args.output,
                manifest_path=args.manifest,
                require_lifecycle_off=True,
            )
            print(json.dumps({
                "mode": "applied",
                "sha256": result["sha256"],
                "sidecar_sha256": result["sidecar_sha256"],
                "dlc_repository": result["dlc_repository"],
                "dlc_release": result["dlc_release"],
                "dlc_commit": result["dlc_commit"],
                "suffix_domains": result["suffix_domains"],
                "exact_domains": result["exact_domains"],
                "cidrs": result["ipv4_cidrs"],
                "ru_zone": result["ru_zone"],
                "output": result["output"],
                "panel_changed": False,
                "firewall_changed": False,
            }, ensure_ascii=False, indent=2))
            return 0

        manifest = load_source_manifest(args.manifest)
        data_dir = verify_dlc_checkout(args.repo_dir, manifest)
        expanded = expand_client_whitelist(
            manifest,
            data_dir,
            ru_zone_path=args.ru_zone,
            pinned_checkout_verified=True,
        )
        summary = {
            "dlc_release": manifest["dlc"]["release"],
            "dlc_commit": manifest["dlc"]["commit"],
            "suffix_domains": len(expanded.suffix_domains),
            "exact_domains": len(expanded.exact_domains),
            "cidrs": len(expanded.networks),
            "ru_zone": expanded.source_metadata["ru_zone"],
            "output": str(Path(args.output)),
        }
        print(json.dumps({"mode": "dry-run", **summary}, ensure_ascii=False, indent=2))
        return 0
    except (DLCExpansionError, RoutingDataError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
