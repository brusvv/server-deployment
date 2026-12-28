#!/usr/bin/env python3
"""Read-only previews and local preparation for optional Routing & Protection components.

The first integration increment deliberately exposes previews only. It never
PATCHes Subscription Templates or Config Profiles and never applies nftables.
The unified client-update action explicitly authorizes synchronization of an already-active whitelist; initial enable and disable operations retain their typed confirmations.
"""
from __future__ import annotations

import argparse
import difflib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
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

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing import (  # noqa: E402
    client_protection,
    client_whitelist_lifecycle,
    client_whitelist_actions as client_whitelist_actions_module,
    client_whitelist_candidate as whitelist_candidate_module,
    domain_sources as domain_sources_module,
    extended_plus_journal,
    generation_source as generation_source_module,
    server_guard as server_guard_module,
    source_provider as source_provider_module,
    source_provider_transaction as source_provider_transaction_module,
)
from management import action_contracts as action_contracts_module  # noqa: E402
from routing.whitelist import api as whitelist_api_module  # noqa: E402
from routing.whitelist import dlc as whitelist_dlc_module  # noqa: E402
from routing.whitelist import renderers as whitelist_renderers_module  # noqa: E402
from routing.common import models as common_models_module  # noqa: E402
from routing.server_guard import (  # noqa: E402
    DEFAULT_SOURCE_FILE as SERVER_GUARD_SOURCE,
    DEFAULT_ZONE_FILE as SERVER_GUARD_ZONE,
    DEFAULT_IPV6_ZONE_FILE as SERVER_GUARD_IPV6_ZONE,
    load_guard_source,
    load_ru_zone,
    load_ru_ipv6_zone,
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
    write_source_override,
    DomainSourceError,
    load_source_override,
    parse_domain_source_document_text,
    render_source_document,
    validate_domain_source_document,
    write_source_override,
)
from routing.whitelist.dlc import expand_dlc_tags  # noqa: E402
from management.action_contracts import ActionPlan, ActionResult, ActionStatus, PlanTarget, ResourceOutcome  # noqa: E402
from routing import dlc_prepare  # noqa: E402

from routing.generation_source import (  # noqa: E402
    GenerationSourceError,
    GenerationSourceStalePlan,
    GenerationSourceRecoveryRequired,
    generation_source_summary,
    prepare_generation_source,
    source_selection_plan,
    apply_source_selection,
)
from routing.source_provider import (  # noqa: E402
    DEFAULT_PROVIDER_FILE as DEFAULT_DOMAIN_PROVIDER_FILE,
    ROSCOMVPN_REPOSITORY,
    ROSCOMVPN_PROXY_TAGS,
    SourceProviderError,
    checkout_path,
    provider_summary,
    resolve_remote_commit,
    validate_provider_document,
    validate_tags,
)
from routing.source_provider_transaction import (  # noqa: E402
    ProviderTransactionError,
    apply_provider_selection_plan,
    build_provider_selection_plan,
    read_provider_selection_manifest,
    read_provider_selection_state,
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


class DomainSourceRecoveryRequired(ProtectionManagerError):
    """The override may have been published, but final verification failed."""

    def __init__(self, recovery_reference: str, message: str):
        super().__init__(message)
        self.recovery_reference = recovery_reference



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


class DomainSourceRecoveryRequired(ProtectionManagerError):
    """The override may have been published, but final verification failed."""

    def __init__(self, recovery_reference: str, message: str):
        super().__init__(message)
        self.recovery_reference = recovery_reference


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
            raise ProtectionManagerError(_operator_text(f"Could not prepare the generation source: {exc}", f"Не удалось подготовить источник генерации: {exc}")) from exc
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
            raise ProtectionManagerError(_operator_text(f"Symlink in {label} path is not allowed: {component}", f"Symlink в пути {label} запрещён: {component}"))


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
        raise ProtectionManagerError(_operator_text(f"Git operation failed: {exc}", f"Ошибка выполнения Git: {exc}")) from exc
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


def _operator_text(english: str, russian: str) -> str:
    """Localize prompts while preserving provider names, paths and CLI identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def select_domain_source_provider(*, input_fn=input) -> ActionResult:
    """Preview and transactionally select the pinned v2fly, RoscomVPN or custom source."""
    if os.geteuid() != 0:
        raise ProtectionManagerError(_operator_text(
            "Domain source provider selection requires root privileges.",
            "Для выбора источника доменов требуются права root."
        ))
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ProtectionManagerError(_operator_text(
            "Domain source provider selection requires an interactive TTY.",
            "Выбор источника доменов требует интерактивного терминала."
        ))

    print(_operator_text("\nClient Whitelist domain source provider:", "\nИсточник доменов Client Whitelist:"))
    print("  1. v2fly/domain-list-community (" + _operator_text("default, manifest-pinned", "по умолчанию, версия закреплена в манифесте") + ")")
    print("  2. RoscomVPN Geosite (" + _operator_text("proxy-oriented categories", "категории для прокси") + ")")
    print("  3. " + _operator_text("Custom GitHub repository (data/<tag> files)", "Собственный репозиторий GitHub (файлы data/<tag>)"))
    print("  0. " + _operator_text("Cancel", "Отмена"))
    choice = input_fn(_operator_text("Provider [1/2/3/0]: ", "Источник [1/2/3/0]: ")).strip()
    if choice == "0":
        return ActionResult.build(
            ActionPlan.build(
                "routing.sources.provider.select",
                targets=(),
                preconditions=("No source files were changed",),
                expected_effects=("Cancel provider selection",),
                confirmation_required=False,
            ),
            ActionStatus.CANCELLED,
            message_code="PROVIDER_SELECTION_CANCELLED",
            message="Provider selection was cancelled; no source files were changed.",
        )
    if choice not in {"1", "2", "3"}:
        raise ProtectionManagerError(_operator_text("Invalid source provider selection.", "Выбран некорректный источник доменов."))

    provider_path = Path(DEFAULT_DOMAIN_PROVIDER_FILE).expanduser().absolute()
    override_path = Path(DEFAULT_DOMAIN_SOURCE_FILE).expanduser().absolute()
    provider_before, override_before = read_provider_selection_state(provider_path, override_path)
    manifest_before = read_provider_selection_manifest(DEFAULT_MANIFEST)
    current_override, _ = load_source_override(override_path, raw_content=override_before)

    provider_id = "v2fly"
    tags: list[str] = []
    repository = ""
    ref = ""
    if choice == "2":
        print(_operator_text("\nRoscomVPN proxy-compatible domain categories:", "\nКатегории RoscomVPN, совместимые с прокси:"))
        for index, tag in enumerate(ROSCOMVPN_PROXY_TAGS, start=1):
            print(f"  {index}. {tag}")
        print(_operator_text(
            "  Use comma-separated numbers; press Enter for YouTube, Google Play and Telegram.",
            "  Введи номера через запятую; Enter — выбрать YouTube, Google Play и Telegram."
        ))
        raw = input_fn(_operator_text("Categories [1,2,3]: ", "Категории [1,2,3]: ")).strip() or "1,2,3"
        try:
            indices = [int(item.strip()) for item in raw.split(",")]
        except ValueError:
            raise ProtectionManagerError(_operator_text(
                "Categories must be comma-separated numbers.",
                "Номера категорий нужно разделять запятыми."
            )) from None
        if not indices or any(index < 1 or index > len(ROSCOMVPN_PROXY_TAGS) for index in indices):
            raise ProtectionManagerError(_operator_text(
                "A RoscomVPN category number is out of range.",
                "Номер категории RoscomVPN вне допустимого диапазона."
            ))
        tags = list(dict.fromkeys(ROSCOMVPN_PROXY_TAGS[index - 1] for index in indices))
        repository = ROSCOMVPN_REPOSITORY
        ref = "master"
        provider_id = "roscomvpn-geosite"
    elif choice == "3":
        from routing.source_provider import normalize_github_repository, normalize_ref
        repository = input_fn(_operator_text(
            "GitHub repository URL [https://github.com/brusvv/routing-sources]: ",
            "URL репозитория GitHub [https://github.com/brusvv/routing-sources]: "
        )).strip()
        repository = normalize_github_repository(repository or "https://github.com/brusvv/routing-sources")
        ref = normalize_ref(input_fn(_operator_text(
            "Branch or tag [main]: ", "Ветка или тег [main]: "
        )).strip() or "main")
        raw_tags = input_fn(_operator_text(
            "List tags/categories separated by commas: ",
            "Теги/категории через запятую: "
        )).strip()
        tags = validate_tags([item.strip() for item in raw_tags.split(",") if item.strip()])
        provider_id = "custom"

    try:
        if provider_id == "v2fly":
            provider_candidate = None
            base_manifest = load_source_manifest(
                overrides_path=None,
                provider_config_path=provider_path,
                manifest_raw=manifest_before,
                provider_config_raw=None,
            )
            tags = list(base_manifest["dlc"]["tags"])
            repository = base_manifest["dlc"]["repository"]
            ref = base_manifest["dlc"]["release"]
            commit = base_manifest["dlc"]["commit"]
        else:
            commit = resolve_remote_commit(repository, ref)
            provider_document = validate_provider_document({
                "schema_version": 1,
                "provider_id": provider_id,
                "repository": repository,
                "ref": ref,
                "commit": commit,
                "tags": tags,
            })
            provider_candidate = yaml.safe_dump(
                provider_document, allow_unicode=True, sort_keys=False
            ).encode("utf-8")
            base_manifest = load_source_manifest(
                overrides_path=None,
                provider_config_path=provider_path,
                manifest_raw=manifest_before,
                provider_config_raw=provider_candidate,
            )
    except (SourceProviderError, DLCExpansionError) as exc:
        raise ProtectionManagerError(_operator_text(
            f"Could not load the selected domain source provider: {exc}",
            f"Не удалось загрузить выбранный источник доменов: {exc}"
        )) from exc

    domains = (
        list(current_override["client_whitelist"]["extra_domains"])
        if current_override is not None
        else list(base_manifest["client_whitelist"]["extra_domains"])
    )
    cidrs = (
        list(current_override["client_whitelist"]["extra_cidrs"])
        if current_override is not None
        else list(base_manifest["client_whitelist"]["extra_cidrs"])
    )
    override_document = validate_domain_source_document({
        "schema_version": 1,
        "dlc": {"tags": tags},
        "client_whitelist": {
            "extra_domains": domains,
            "extra_cidrs": cidrs,
        },
    })
    override_candidate = yaml.safe_dump(
        override_document, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode("utf-8")

    try:
        plan = build_provider_selection_plan(
            provider_path=provider_path,
            override_path=override_path,
            provider_candidate=provider_candidate,
            override_candidate=override_candidate,
            expected_provider_raw=provider_before,
            expected_override_raw=override_before,
            expected_manifest_raw=manifest_before,
        )
    except Exception as exc:
        raise ProtectionManagerError(_operator_text(
            f"Could not build a safe provider-selection plan: {exc}",
            f"Не удалось построить безопасный план выбора источника: {exc}"
        )) from exc

    print_json({"action_plan": plan.to_dict()})
    print(_operator_text(
        f"\nSelected provider: {provider_id}\nRepository: {repository}\nRef: {ref}\nCommit: {commit}\nDLC tags: {len(tags)}\nPreserved extra domains: {len(domains)}\nPreserved CIDRs: {len(cidrs)}\nBoth source files will be updated under one recoverable transaction. Generated Client Whitelist artifacts must be rebuilt separately; Panel and firewall state will not change.",
        f"\nВыбранный источник: {provider_id}\nРепозиторий: {repository}\nRef: {ref}\nCommit: {commit}\nDLC-тегов: {len(tags)}\nСохранено дополнительных доменов: {len(domains)}\nСохранено CIDR: {len(cidrs)}\nОба файла будут изменены одной транзакцией с восстановлением. Артефакты Client Whitelist потребуется пересобрать отдельно; Panel и firewall не изменяются."
    ))
    answer = input_fn(_operator_text(
        "Apply this exact provider-selection plan? [y/N]: ",
        "Применить именно этот план выбора источника? [y/N]: "
    )).strip().lower()
    if answer not in {"y", "yes"}:
        return ActionResult.build(
            plan, ActionStatus.CANCELLED,
            message_code="PROVIDER_SELECTION_CANCELLED",
            message="Provider selection was cancelled; no source files were changed.",
        )

    try:
        return apply_provider_selection_plan(
            plan,
            provider_path=provider_path,
            override_path=override_path,
            provider_candidate=provider_candidate,
            override_candidate=override_candidate,
        )
    except ProviderTransactionError as exc:
        raise ProtectionManagerError(_operator_text(
            f"Provider selection could not be applied safely: {exc}",
            f"Не удалось безопасно применить выбор источника: {exc}"
        )) from exc


class DLCCheckoutRecoveryRequired(ProtectionManagerError):
    """The pinned checkout may have changed and its previous state was not restored."""

    def __init__(self, checkout_path: str, message: str):
        super().__init__(message)
        self.recovery_reference = checkout_path


def _checkout_lock(target: Path) -> int:
    """Acquire a per-checkout lock kept outside the Git working tree."""
    _reject_symlink_components(target, "DLC checkout")
    parent = target.parent
    _reject_symlink_components(parent, "DLC checkout parent")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = parent / ("." + target.name + ".lock")
    _reject_symlink_components(lock_path, "DLC checkout lock")
    try:
        fd = os.open(
            lock_path,
            os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
    except OSError as exc:
        raise ProtectionManagerError(f"Could not open DLC checkout lock {lock_path}: {exc}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ProtectionManagerError("DLC checkout lock must be a regular file")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd
    except Exception:
        os.close(fd)
        raise


def ensure_pinned_dlc_checkout(
    repo_dir: str | Path | None = None,
    *,
    manifest_path: str | Path = DEFAULT_MANIFEST,
    repository_root: str | Path | None = None,
) -> Path:
    """Prepare the exact manifest pin under a resource lock; never reset dirty trees."""
    manifest = load_source_manifest(manifest_path, repository_root=repository_root)
    source = manifest["dlc"]
    target = Path(repo_dir or _active_dlc_repo_dir(manifest)).expanduser().absolute()
    _reject_symlink_components(target, "DLC checkout")

    if shutil.which("git") is None:
        raise ProtectionManagerError(_operator_text("Git is required to fetch the pinned Client Whitelist source.", "Для получения закреплённого источника Client Whitelist требуется Git."))

    lock_fd = _checkout_lock(target)
    try:
        _reject_symlink_components(target, "DLC checkout")
        cloned = False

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
                raise ProtectionManagerError(_operator_text(f"Could not inspect or update the DLC checkout: {exc}", f"Не удалось проверить или обновить DLC checkout: {exc}")) from exc

        if target.exists():
            if not target.is_dir():
                raise ProtectionManagerError(_operator_text(f"DLC checkout path is not a directory: {target}", f"Путь DLC checkout не является каталогом: {target}"))
            try:
                return verify_dlc_checkout(target, manifest)
            except DLCExpansionError as verify_error:
                if "DLC checkout commit mismatch:" not in str(verify_error):
                    raise

            status = git("status", "--porcelain", "--untracked-files=all").stdout.strip()
            if status:
                raise ProtectionManagerError(
                    _operator_text("DLC checkout has local modifications or untracked files; refusing to update it.", "В DLC checkout есть локальные изменения или неотслеживаемые файлы; обновление запрещено.")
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
                    _operator_text("Existing DLC checkout origin does not match the active source provider; refusing to modify it.", "Origin существующего DLC checkout не совпадает с активным источником; изменение каталога запрещено.")
                )
            current_commit = git("rev-parse", "--verify", "HEAD").stdout.strip()
            if current_commit == source["commit"]:
                return verify_dlc_checkout(target, manifest)

            try:
                # Fetch the exact object before asking Git to evaluate ancestry.
                git("fetch", "--quiet", "origin", source["commit"], timeout=300)
                fetched = git("rev-parse", "--verify", source["commit"] + "^{commit}").stdout.strip()
                if fetched != source["commit"]:
                    raise ProtectionManagerError(_operator_text("Fetched DLC object does not match the manifest pin.", "Полученный объект DLC не совпадает с commit, закреплённым в манифесте."))

                ancestor = git(
                    "merge-base", "--is-ancestor", current_commit, source["commit"],
                    check=False,
                )
                if ancestor.returncode != 0:
                    raise ProtectionManagerError(_operator_text(
                        "The pinned DLC commit is not a fast-forward from the existing checkout; manual reconciliation is required.",
                        "Закреплённый commit DLC не является fast-forward относительно текущего checkout; требуется ручная сверка."
                    ))
                git("checkout", "--quiet", "--detach", source["commit"], timeout=120)
                return verify_dlc_checkout(target, manifest)
            except Exception as exc:
                try:
                    git("checkout", "--quiet", "--detach", current_commit, timeout=120)
                    restored = git("rev-parse", "--verify", "HEAD").stdout.strip()
                    if restored != current_commit:
                        raise ProtectionManagerError(
                            f"rollback read-back mismatch: expected {current_commit}, got {restored}"
                        )
                except Exception as rollback_exc:
                    raise DLCCheckoutRecoveryRequired(
                        str(target),
                        _operator_text(
                            f"DLC pin update failed ({exc}) and previous checkout restore failed ({rollback_exc}). Inspect {target} before retrying.",
                            f"Не удалось обновить закреплённый DLC commit ({exc}) и восстановить предыдущий checkout ({rollback_exc}). Проверьте {target} перед повторной попыткой."
                        ),
                    ) from exc
                if isinstance(exc, ProtectionManagerError):
                    raise
                raise ProtectionManagerError(_operator_text(f"Could not advance the clean DLC checkout: {exc}", f"Не удалось обновить чистый DLC checkout: {exc}")) from exc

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
                ["git", "-C", str(target), "fetch", "--quiet", "origin", source["commit"]],
                check=True,
                capture_output=True,
                text=True,
                timeout=300,
            )
            subprocess.run(
                ["git", "-C", str(target), "checkout", "--detach", source["commit"]],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
            return verify_dlc_checkout(target, manifest)
        except Exception as exc:
            if cloned and target.is_dir() and not target.is_symlink():
                try:
                    shutil.rmtree(target)
                except OSError as cleanup_exc:
                    raise DLCCheckoutRecoveryRequired(
                        str(target),
                        _operator_text(
                            f"New DLC checkout could not be verified and cleanup failed ({cleanup_exc}). Inspect {target} before retrying.",
                            f"Новый DLC checkout не прошёл проверку, а очистка не удалась ({cleanup_exc}). Проверьте {target} перед повторной попыткой."
                        ),
                    ) from exc
            if isinstance(exc, ProtectionManagerError):
                raise
            raise ProtectionManagerError(
                _operator_text(f"Could not fetch/verify the pinned DLC commit {source['commit']}: {exc}", f"Не удалось получить или проверить закреплённый DLC commit {source['commit']}: {exc}")
            ) from exc
    finally:
        os.close(lock_fd)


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
    """Publish an immutable, verified backup without replacing an existing name."""
    _reject_symlink_components(source, "domain source override")
    if not source.is_file():
        raise ProtectionManagerError(_operator_text(f"Domain source override is not a regular file: {source}", f"Файл переопределения источников доменов не является обычным файлом: {source}"))
    info = source.stat()
    if info.st_size > 256 * 1024:
        raise ProtectionManagerError(_operator_text("Domain source override exceeds 256 KiB.", "Файл переопределения источников доменов превышает 256 КиБ."))
    raw = source.read_bytes()
    expected_digest = hashlib.sha256(raw).hexdigest()
    target_dir = Path(backup_dir).expanduser().absolute()
    _reject_symlink_components(target_dir, "domain source backup")
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    descriptor, temporary = tempfile.mkstemp(prefix=".client-whitelist-sources.", dir=str(target_dir))
    temporary_path = Path(temporary)
    published: Path | None = None
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

        sequence = 0
        while published is None:
            suffix = "" if sequence == 0 else f"-{sequence}"
            candidate = target_dir / f"client-whitelist-sources-{stamp}{suffix}.yaml"
            try:
                # A hard link is an atomic no-overwrite publication on this filesystem.
                os.link(temporary_path, candidate)
                published = candidate
            except FileExistsError:
                sequence += 1

        directory_fd = os.open(target_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

        backup_raw = published.read_bytes()
        backup_info = published.stat()
        if (
            hashlib.sha256(backup_raw).hexdigest() != expected_digest
            or backup_raw != raw
            or not stat.S_ISREG(backup_info.st_mode)
            or stat.S_IMODE(backup_info.st_mode) != 0o600
        ):
            raise ProtectionManagerError(_operator_text(
                "The domain source backup failed read-back verification and was preserved for inspection.",
                "Резервная копия источников доменов не прошла проверку чтением и сохранена для проверки."
            ))
        return published
    except Exception:
        if published is not None:
            # Never remove a published backup after an ambiguous verification failure.
            pass
        raise
    finally:
        try:
            temporary_path.unlink()
        except OSError:
            pass


def save_domain_source_overrides(
    document: dict[str, Any],
    *,
    confirmed: bool = False,
    override_file: str | Path = DEFAULT_DOMAIN_SOURCE_FILE,
    repo_dir: str | Path | None = None,
    backup_dir: str | Path | None = None,
    expected_old_digest: str | None | object = ...,
    action_plan: ActionPlan | None = None,
) -> dict[str, Any] | ActionResult:
    """Validate a complete source edit, verify pinned DLC tags and save privately."""
    if confirmed is not True:
        raise ProtectionManagerError(_operator_text("Saving domain source changes requires explicit confirmation.", "Для сохранения изменений источников доменов требуется явное подтверждение."))
    try:
        validated = validate_domain_source_document(document)
    except DomainSourceError as exc:
        raise ProtectionManagerError(_operator_text(f"Invalid domain source document: {exc}", f"Некорректный документ источников доменов: {exc}")) from exc

    candidate_bytes = yaml.safe_dump(
        validated, allow_unicode=True, sort_keys=False, default_flow_style=False,
    ).encode("utf-8")
    candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
    if action_plan is not None:
        if action_plan.action_id != "routing.sources.edit":
            raise ProtectionManagerError("The supplied action plan does not authorize domain source editing.")
        if f"candidate_document_sha256:{candidate_digest}" not in action_plan.preconditions:
            raise ProtectionManagerError("The edited document does not match the confirmed action plan.")
        if len(action_plan.targets) != 1 or action_plan.targets[0].resource_id != "routing.sources.override":
            raise ProtectionManagerError("The confirmed action plan targets a different resource.")

    base_manifest, generation_context = _load_generation_manifest(overrides_path=None)
    selected_repo = Path(repo_dir) if repo_dir is not None else _active_dlc_repo_dir(base_manifest)
    data_dir = verify_dlc_checkout(selected_repo, base_manifest)
    try:
        suffix, exact = expand_dlc_tags(
            validated["dlc"]["tags"], data_dir,
            reject_unsupported=base_manifest.get("_source_provider_id", "v2fly") != "v2fly",
        )
    except DLCExpansionError as exc:
        raise ProtectionManagerError(_operator_text(f"DLC tag validation failed: {exc}", f"Проверка DLC-тегов не пройдена: {exc}")) from exc
    if not suffix and not exact:
        raise ProtectionManagerError(_operator_text("Selected DLC tags produced no domains.", "Выбранные DLC-теги не содержат доменов."))

    target = Path(override_file).expanduser().absolute()
    if (
        target == Path(DEFAULT_DOMAIN_SOURCE_FILE).expanduser().absolute()
        and action_plan is None
    ):
        raise ProtectionManagerError(
            "active source override writes require the reviewed routing.sources.edit ActionPlan"
        )
    _reject_symlink_components(target, "domain source override")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent_info = target.parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.geteuid():
        raise ProtectionManagerError(_operator_text(
            "Domain source directory must be owned by the current operator.",
            "Каталог источников доменов должен принадлежать текущему оператору."
        ))
    if stat.S_IMODE(parent_info.st_mode) != 0o700:
        os.chmod(target.parent, 0o700)
        parent_info = target.parent.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.geteuid()
            or stat.S_IMODE(parent_info.st_mode) != 0o700
        ):
            raise ProtectionManagerError(_operator_text(
                "Domain source directory is not private after preparation.",
                "Каталог источников доменов не удалось сделать приватным."
            ))
    lock_path = target.parent / ".client-whitelist-overrides.lock"
    _reject_symlink_components(lock_path, "domain source override lock")
    lock_fd = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0),
        0o600,
    )
    backup = None
    try:
        lock_info = os.fstat(lock_fd)
        if (
            not stat.S_ISREG(lock_info.st_mode)
            or lock_info.st_uid != os.geteuid()
            or lock_info.st_nlink != 1
            or stat.S_IMODE(lock_info.st_mode) != 0o600
        ):
            raise ProtectionManagerError(_operator_text(
                "Domain source lock must be an operator-owned, private, single-link regular file.",
                "Файл блокировки источников доменов должен принадлежать оператору, иметь режим 0600 и одну жёсткую ссылку."
            ))
        with os.fdopen(os.dup(lock_fd), "r+") as lock_stream:
            fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX)
            old_override, old_digest = load_source_override(target)
            if action_plan is not None and action_plan.targets[0].expected_state_sha256 != old_digest:
                raise ProtectionManagerError("The confirmed action plan has an inconsistent original-state fingerprint.")
            if expected_old_digest is not ... and old_digest != expected_old_digest:
                raise ProtectionManagerError(_operator_text(
                    "The source override changed while the editor was open; reopen it and review the current version.",
                    "Файл источников изменился, пока редактор был открыт; откройте его заново и проверьте актуальную версию."
                ))
            canonical_before = (
                yaml.safe_dump(old_override, allow_unicode=True, sort_keys=False)
                if old_override is not None else None
            )
            canonical_after = yaml.safe_dump(validated, allow_unicode=True, sort_keys=False)
            if canonical_before == canonical_after:
                if action_plan is not None:
                    return ActionResult.build(
                        action_plan, ActionStatus.SUCCEEDED,
                        message_code="DOMAIN_SOURCE_NO_CHANGE",
                        message="The source document already matches the requested configuration.",
                    )
                return {
                    "mode": "NO_CHANGE",
                    "override_file": str(target),
                    "override_sha256": old_digest,
                    "backup": None,
                    "changes_saved": False,
                }

            if target.exists():
                chosen_backup_dir = backup_dir or (
                    remnawave_api.DEFAULT_STATE_DIR / "routing" / "backups" / "domain-sources"
                )
                backup = _backup_domain_source_file(target, backup_dir=chosen_backup_dir)

            try:
                # The editor transaction already owns the same override lock.
                digest = domain_sources_module._write_source_override_locked(validated, path=target, lock_held=True)
            except (DomainSourceError, OSError) as exc:
                try:
                    current_raw = target.read_bytes()
                    current_digest = hashlib.sha256(current_raw).hexdigest()
                except OSError:
                    current_digest = "unreadable" if target.exists() else None
                if action_plan is not None and current_digest != old_digest:
                    raise DomainSourceRecoveryRequired(
                        str(target),
                        "The override may have been replaced, but final file verification failed.",
                    ) from exc
                raise ProtectionManagerError(_operator_text(f"Could not save domain source overrides: {exc}", f"Не удалось сохранить переопределения источников доменов: {exc}")) from exc

            try:
                effective, _ = _load_generation_manifest(overrides_path=target)
            except Exception as exc:
                if action_plan is not None:
                    raise DomainSourceRecoveryRequired(
                        str(target),
                        "The override was replaced, but effective-manifest verification failed.",
                    ) from exc
                raise
    finally:
        os.close(lock_fd)
    if action_plan is not None:
        return ActionResult.build(
            action_plan, ActionStatus.VERIFIED,
            message_code="DOMAIN_SOURCE_OVERRIDE_VERIFIED",
            message="The local source override was saved and verified; generated artifacts must be rebuilt separately.",
            changed=True,
            verified_checks=(
                "override_sha256_read_back",
                "override_file_mode_0600",
                "effective_manifest_loaded",
                "backup_published_and_verified" if backup else "no_previous_override_to_backup",
            ),
        )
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
) -> dict[str, Any] | ActionResult:
    """Open the Client Whitelist source document in a local editor; SAVE is required."""

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ProtectionManagerError(_operator_text("Domain source editing requires an interactive TTY.", "Редактирование источников доменов требует интерактивного терминала."))
    if os.geteuid() != 0:
        raise ProtectionManagerError(_operator_text("Domain source editing requires root privileges.", "Редактирование источников доменов требует прав root."))

    current_manifest, _ = _load_generation_manifest(overrides_path=override_file)
    editor_expected_digest = current_manifest.get("_source_overrides_sha256")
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
            raise ProtectionManagerError(_operator_text("No text editor found; set EDITOR or install nano.", "Текстовый редактор не найден; задай EDITOR или установи nano."))
        if not command or shutil.which(command[0]) is None:
            raise ProtectionManagerError(_operator_text(f"Editor executable not found: {command[0] if command else ''}.", f"Исполняемый файл редактора не найден: {command[0] if command else ''}."))
        try:
            result = subprocess.run([*command, str(temp_path)], check=False)
        except OSError as exc:
            raise ProtectionManagerError(_operator_text(f"Could not start text editor: {exc}", f"Не удалось запустить текстовый редактор: {exc}")) from exc
        if result.returncode != 0:
            raise ProtectionManagerError(_operator_text(f"Text editor exited with status {result.returncode}.", f"Текстовый редактор завершился с кодом {result.returncode}."))

        try:
            document = parse_domain_source_document_text(temp_path.read_bytes())
        except (OSError, DomainSourceError) as exc:
            raise ProtectionManagerError(_operator_text(f"Edited domain source document is invalid: {exc}", f"Отредактированный документ источников доменов некорректен: {exc}")) from exc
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
        print(_operator_text(
            "\nThe editor changes only Client Whitelist domain sources (DLC tags, extra domains and IPv4 CIDRs). The pinned repository/commit is unchanged.",
            "\nРедактируются только источники Client Whitelist: DLC-теги, дополнительные домены и IPv4 CIDR. Закреплённый репозиторий и commit не меняются."
        ))
        target = Path(override_file).expanduser().absolute()
        candidate_bytes = yaml.safe_dump(
            validate_domain_source_document(document),
            allow_unicode=True, sort_keys=False, default_flow_style=False,
        ).encode("utf-8")
        candidate_digest = hashlib.sha256(candidate_bytes).hexdigest()
        plan = ActionPlan.build(
            "routing.sources.edit",
            targets=(PlanTarget(
                resource_id="routing.sources.override",
                ownership="managed",
                expected_state_sha256=editor_expected_digest,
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
        print_json({"action_plan": plan.to_dict()})
        answer = input_fn(_operator_text(
            "Type SAVE to persist this exact source plan: ",
            "Введите SAVE для применения именно этого плана: "
        )).strip()
        if answer != "SAVE":
            return ActionResult.build(
                plan, ActionStatus.CANCELLED,
                message_code="DOMAIN_SOURCE_EDIT_CANCELLED",
                message="No changes were made.",
            )
        try:
            return save_domain_source_overrides(
                document,
                confirmed=True,
                override_file=override_file,
                repo_dir=selected_repo,
                expected_old_digest=editor_expected_digest,
                action_plan=plan,
            )
        except DomainSourceRecoveryRequired as exc:
            return ActionResult.build(
                plan, ActionStatus.RECOVERY_REQUIRED,
                message_code="DOMAIN_SOURCE_EDIT_RECOVERY_REQUIRED",
                message="The referenced override file may have been replaced. Inspect it and its timestamped backup in the domain-sources backup directory before retrying; no automatic rollback was attempted.",
                changed=True,
                recovery_reference=exc.recovery_reference,
            )
        except ProtectionManagerError:
            return ActionResult.build(
                plan, ActionStatus.FAILED,
                message_code="DOMAIN_SOURCE_EDIT_FAILED",
                message="The source override was not saved; review the reported precondition or validation error.",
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
    require_lifecycle_off: bool = True,
) -> dict[str, Any]:
    """Build local bytes under the shared lease; refuse to desynchronize an ACTIVE Panel lifecycle."""
    output_path = Path(output).expanduser().absolute()
    ru_zone_path = Path(ru_zone).expanduser().absolute()
    default_manifest = (
        Path(manifest_path).expanduser().absolute()
        == Path(DEFAULT_MANIFEST).expanduser().absolute()
    )
    config_path = Path(generation_source_module.CONFIG_FILE).expanduser().absolute()
    config_before = generation_source_module.read_source_config(config_path)
    manifest, generation_context = _load_generation_manifest(
        manifest_path=manifest_path
    )
    selected_manifest = Path(generation_context["manifest_path"]).expanduser().absolute()
    repository_root = Path(generation_context["repository_root"]).expanduser().absolute()
    preliminary_repo = Path(
        repo_dir or _active_dlc_repo_dir(manifest)
    ).expanduser().absolute()
    lifecycle_path = Path(
        client_whitelist_lifecycle.DEFAULT_STATE_FILE
    ).expanduser().absolute()
    preliminary_context = _client_whitelist_candidate_context(
        generation_context,
        manifest,
        preliminary_repo,
        output_path,
        ru_zone_path,
        lifecycle_path,
    )
    lock_paths = _client_whitelist_lock_paths(preliminary_context)

    with whitelist_candidate_module.ordered_lock_lease(lock_paths):
        _verify_generation_snapshot_identity(generation_context)
        lifecycle_status = client_whitelist_lifecycle.status(lifecycle_path).get("status")
        if require_lifecycle_off and lifecycle_status != "OFF":
            raise ProtectionManagerError(
                "local-only Client Whitelist build is blocked while lifecycle state is "
                + str(lifecycle_status)
                + "; use client-update to preview and apply one exact candidate with Panel synchronization"
            )
        if (
            default_manifest
            and generation_source_module.read_source_config(config_path) != config_before
        ):
            raise ProtectionManagerError(
                "Generation source selection changed while the local build lock set was prepared"
            )
        # Reload all file-backed sources only after their shared locks are held.
        manifest = load_source_manifest(
            selected_manifest,
            overrides_path=DEFAULT_DOMAIN_SOURCE_FILE,
            provider_config_path=DEFAULT_DOMAIN_PROVIDER_FILE,
            repository_root=repository_root,
        )
        selected_repo = Path(
            repo_dir or _active_dlc_repo_dir(manifest)
        ).expanduser().absolute()
        if selected_repo != preliminary_repo:
            raise ProtectionManagerError(
                "DLC provider selection changed while the local build lock set was prepared"
            )
        data_dir = verify_dlc_checkout(selected_repo, manifest)
        dlc_probe = _client_whitelist_git_context(selected_repo)
        if (
            dlc_probe["head"] != manifest["dlc"]["commit"]
            or dlc_probe["worktree"] != "clean"
        ):
            raise ProtectionManagerError(
                "DLC checkout identity changed or is dirty; local build was refused"
            )

        observed_dlc_files: dict[str, dict[str, Any]] = {}
        expanded = expand_client_whitelist(
            manifest,
            data_dir,
            ru_zone_path=ru_zone_path,
            pinned_checkout_verified=True,
            observed_dlc_files=observed_dlc_files,
        )
        artifact_bytes, sidecar_bytes = whitelist_dlc_module.render_expansion_candidate(
            expanded,
            overrides_path=DEFAULT_DOMAIN_SOURCE_FILE,
            expected_manifest=manifest,
        )

        sidecar_path = Path(str(output_path) + ".manifest.json")
        before_artifact = whitelist_candidate_module.observe_file(
            "artifact.current", output_path
        )[0]
        before_sidecar = whitelist_candidate_module.observe_file(
            "provenance.current", sidecar_path
        )[0]
        expected_before = {
            "artifact": (
                whitelist_dlc_module._TX_ABSENT
                if before_artifact.state == "absent"
                else str(before_artifact.sha256)
            ),
            "sidecar": (
                whitelist_dlc_module._TX_ABSENT
                if before_sidecar.state == "absent"
                else str(before_sidecar.sha256)
            ),
        }
        digest = whitelist_dlc_module.publish_expansion_candidate(
            output_path,
            artifact_bytes,
            sidecar_bytes,
            expected_before=expected_before,
            lock_held=True,
        )

    return {
        "mode": "LOCAL_ARTIFACT_BUILT",
        "generation_source": _generation_source_details(generation_context),
        "output": str(output_path),
        "sha256": digest,
        "sidecar_sha256": hashlib.sha256(sidecar_bytes).hexdigest(),
        "dlc_repository": manifest["dlc"]["repository"],
        "dlc_release": manifest["dlc"]["release"],
        "dlc_commit": manifest["dlc"]["commit"],
        "suffix_domains": len(expanded.suffix_domains),
        "exact_domains": len(expanded.exact_domains),
        "total_domains": expanded.domain_count,
        "ipv4_cidrs": expanded.cidr_count,
        "ru_zone": expanded.source_metadata["ru_zone"],
        "panel_changed": False,
        "firewall_changed": False,
    }



_CANDIDATE_INPUT_ANY = object()
_CANDIDATE_NONE = "<none>"


def _ensure_private_candidate_directory(path: str | Path) -> Path:
    target = Path(path).expanduser().absolute()
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ProtectionManagerError(f"symlink in Client Whitelist private state path: {component}")
    try:
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = target.stat(follow_symlinks=False)
    except OSError as exc:
        raise ProtectionManagerError(f"cannot prepare private Client Whitelist directory {target}: {exc}") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        raise ProtectionManagerError(f"Client Whitelist directory must be owned by the current operator: {target}")
    if info.st_mode & stat.S_ISVTX or info.st_mode & stat.S_IWOTH:
        raise ProtectionManagerError(
            f"refusing to change permissions on a shared or world-writable directory: {target}"
        )
    if stat.S_IMODE(info.st_mode) != 0o700:
        try:
            os.chmod(target, 0o700)
        except OSError as exc:
            raise ProtectionManagerError(f"cannot restrict Client Whitelist directory permissions: {target}: {exc}") from exc
    final = target.stat(follow_symlinks=False)
    if not stat.S_ISDIR(final.st_mode) or final.st_uid != os.geteuid() or stat.S_IMODE(final.st_mode) != 0o700:
        raise ProtectionManagerError(f"Client Whitelist directory is not private: {target}")
    return target


def _verify_generation_snapshot_identity(generation_context: dict[str, Any]) -> None:
    """Reject a GitHub snapshot that no longer matches the source-selection result."""
    if generation_context.get("source") != "github":
        return
    root = Path(generation_context["repository_root"]).expanduser().absolute()
    snapshot = Path(generation_context.get("snapshot_path") or "").expanduser().absolute()
    if root != snapshot:
        raise ProtectionManagerError(
            "Generation source repository root no longer matches the prepared GitHub snapshot path"
        )
    probe = _client_whitelist_git_context(root)
    expected_repository = str(generation_context.get("repository") or "")
    try:
        actual_remote = generation_source_module._canonical_remote(probe["origin"])
        expected_remote = generation_source_module._canonical_remote(expected_repository)
    except Exception as exc:
        raise ProtectionManagerError(
            f"cannot validate Generation snapshot origin: {exc}"
        ) from exc
    expected_commit = generation_context.get("commit")
    if (
        not expected_repository
        or actual_remote != expected_remote
        or not isinstance(expected_commit, str)
        or probe["head"] != expected_commit
        or probe["worktree"] != "clean"
    ):
        raise ProtectionManagerError(
            "Generation GitHub snapshot changed after preparation; re-run candidate preview"
        )


def _client_whitelist_git_context(path: str | Path) -> dict[str, str]:
    root = Path(path).expanduser().absolute()

    def git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-C", str(root), *args],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProtectionManagerError(f"cannot inspect source checkout {root}: {exc}") from exc
        return result.stdout.strip() if result.returncode == 0 else _CANDIDATE_NONE

    origin = git("remote", "get-url", "origin")
    if "://" in origin:
        authority = origin.split("://", 1)[1].split("/", 1)[0]
        if "@" in authority:
            raise ProtectionManagerError("source checkout origin contains embedded credentials")
    head = git("rev-parse", "--verify", "HEAD")
    branch = git("branch", "--show-current") or "<detached>"
    status = git("status", "--porcelain", "--untracked-files=all")
    worktree = "unknown" if status == _CANDIDATE_NONE else ("dirty" if status else "clean")
    return {
        "origin": origin or _CANDIDATE_NONE,
        "head": head or _CANDIDATE_NONE,
        "branch": branch,
        "worktree": worktree,
    }


def _client_whitelist_lock_paths(context: dict[str, str]) -> tuple[Path, ...]:
    paths: list[Path] = []

    config_value = context.get("generation.config_path", _CANDIDATE_NONE)
    if config_value != _CANDIDATE_NONE:
        config_path = Path(config_value)
        paths.append(config_path.parent / ("." + config_path.name + ".lock"))

    snapshot_value = context.get("generation.snapshot_path", _CANDIDATE_NONE)
    if snapshot_value != _CANDIDATE_NONE:
        snapshot = Path(snapshot_value)
        paths.append(snapshot.parent / ("." + snapshot.name + ".lock"))

    provider = Path(context["source.provider_path"])
    override = Path(context["source.override_path"])
    if provider.parent != override.parent:
        raise ProtectionManagerError("Client Whitelist provider config and overrides must share one state directory")
    provider_override_locks = (
        provider.parent / ("." + provider.name + ".lock"),
        provider.parent / ".client-whitelist-overrides.lock",
    )
    paths.extend(sorted(provider_override_locks, key=lambda item: str(item)))

    checkout = Path(context["dlc.checkout_path"])
    paths.append(checkout.parent / ("." + checkout.name + ".lock"))

    output = Path(context["artifact.path"])
    paths.append(output.parent / ("." + output.name + ".lock"))

    ru_zone_lock = Path(context["ru_zone.lock_path"])
    paths.append(ru_zone_lock)
    paths.append(Path(context["ru_zone.ipv6_lock_path"]))

    lifecycle_path = Path(context["lifecycle.state_path"])
    paths.append(lifecycle_path.parent / ".client-whitelist-lifecycle.lock")

    unique = tuple(sorted(set(paths), key=lambda item: str(item)))
    for lock_path in unique:
        _ensure_private_candidate_directory(lock_path.parent)
    return unique


def _add_client_whitelist_observation(
    observations: list[Any],
    resource_id: str,
    path: str | Path,
    *,
    expected_sha256: str | None | object = _CANDIDATE_INPUT_ANY,
) -> Any:
    fingerprint, _raw = whitelist_candidate_module.observe_file(resource_id, path)
    if expected_sha256 is None and fingerprint.state != "absent":
        raise ProtectionManagerError(
            f"Client Whitelist input {resource_id} appeared after it was read for generation"
        )
    if isinstance(expected_sha256, str) and (
        fingerprint.state != "present" or fingerprint.sha256 != expected_sha256
    ):
        raise ProtectionManagerError(
            f"Client Whitelist input {resource_id} changed while the candidate was being prepared"
        )
    observations.append(fingerprint)
    return fingerprint


def _client_whitelist_candidate_context(
    generation_context: dict[str, Any],
    manifest: dict[str, Any],
    selected_repo: Path,
    output: Path,
    ru_zone: Path,
    lifecycle_state_file: Path,
) -> dict[str, str]:
    repository_root = Path(generation_context["repository_root"]).expanduser().absolute()
    manifest_path = Path(generation_context["manifest_path"]).expanduser().absolute()
    source_probe = _client_whitelist_git_context(repository_root)
    selection_root = Path(generation_source_module.ROOT).expanduser().absolute()
    selection_probe = _client_whitelist_git_context(selection_root)
    dlc_probe = _client_whitelist_git_context(selected_repo)

    context = {
        "generation.source_kind": str(generation_context.get("source") or "local"),
        "generation.config_path": str(Path(generation_source_module.CONFIG_FILE).expanduser().absolute())
            if Path(manifest_path) == Path(DEFAULT_MANIFEST).expanduser().absolute()
            else _CANDIDATE_NONE,
        "generation.branch_selector": os.environ.get("SD_GENERATION_GITHUB_BRANCH", "").strip() or _CANDIDATE_NONE,
        "generation.repository_root": str(repository_root),
        "generation.manifest_path": str(manifest_path),
        "generation.snapshot_path": str(Path(generation_context["snapshot_path"]).expanduser().absolute())
            if generation_context.get("snapshot_path") else _CANDIDATE_NONE,
        "generation.branch": str(generation_context.get("branch") or _CANDIDATE_NONE),
        "generation.repository": str(generation_context.get("repository") or _CANDIDATE_NONE),
        "generation.commit": str(generation_context.get("commit") or _CANDIDATE_NONE),
        "generation.repo_origin": source_probe["origin"],
        "generation.repo_head": source_probe["head"],
        "generation.repo_branch": source_probe["branch"],
        "generation.repo_worktree": source_probe["worktree"],
        "generation.selection_root": str(selection_root),
        "generation.selection_origin": selection_probe["origin"],
        "generation.selection_head": selection_probe["head"],
        "generation.selection_branch": selection_probe["branch"],
        "generation.selection_worktree": selection_probe["worktree"],
        "source.provider_path": str(Path(manifest["_source_provider_config_path"]).expanduser().absolute()),
        "source.override_path": str(Path(manifest["_source_override_path"]).expanduser().absolute())
            if manifest.get("_source_override_path") else str(Path(DEFAULT_DOMAIN_SOURCE_FILE).expanduser().absolute()),
        "source.archive_name": str(manifest["source"]["archive"]),
        "source.archive_sha256": str(manifest["source"]["archive_sha256"]),
        "source.guide_name": str(manifest["guide"]["file"]),
        "source.guide_sha256": str(manifest["guide"]["sha256"]),
        "dlc.checkout_path": str(selected_repo.expanduser().absolute()),
        "dlc.repository": str(manifest["dlc"]["repository"]),
        "dlc.release": str(manifest["dlc"]["release"]),
        "dlc.commit": str(manifest["dlc"]["commit"]),
        "dlc.origin": dlc_probe["origin"],
        "dlc.head": dlc_probe["head"],
        "dlc.branch": dlc_probe["branch"],
        "dlc.worktree": dlc_probe["worktree"],
        "artifact.path": str(output.expanduser().absolute()),
        "lifecycle.state_path": str(lifecycle_state_file.expanduser().absolute()),
        "ru_zone.path": str(ru_zone.expanduser().absolute()),
        "ru_zone.lock_path": str(
            remnawave_api.DEFAULT_STATE_DIR / "routing" / "locks" / ".ru-zone.lock"
        ),
        "ru_zone.policy": "IPv4 source is parsed and overlap-validated by Client Whitelist",
        "ru_zone.ipv6.path": str(
            Path(os.environ.get("SD_RU_IPV6_ZONE_FILE", str(SERVER_GUARD_IPV6_ZONE)))
            .expanduser().absolute()
        ),
        "ru_zone.ipv6_lock_path": str(
            remnawave_api.DEFAULT_STATE_DIR / "routing" / "locks" / ".ru6-zone.lock"
        ),
        "ru_zone.ipv6.policy": (
            "tracked and separately validated; not consumed by current Client Whitelist IPv4-only renderer"
        ),
    }
    for key, value in context.items():
        if not isinstance(value, str) or not value:
            raise ProtectionManagerError(f"Client Whitelist candidate context {key} is invalid")
    return context


def _current_client_whitelist_candidate_context(expected: dict[str, str]) -> dict[str, str]:
    current = dict(expected)
    config_path = expected.get("generation.config_path", _CANDIDATE_NONE)
    if config_path != _CANDIDATE_NONE:
        config = generation_source_module.read_source_config(config_path)
        current["generation.source_kind"] = str(config.get("source") or "local")
        current["generation.branch_selector"] = (
            os.environ.get("SD_GENERATION_GITHUB_BRANCH", "").strip() or _CANDIDATE_NONE
        )

    for path_key, prefix in (
        ("generation.repository_root", "generation.repo"),
        ("generation.selection_root", "generation.selection"),
        ("dlc.checkout_path", "dlc"),
    ):
        info = _client_whitelist_git_context(expected[path_key])
        current[prefix + "_origin" if prefix != "dlc" else "dlc.origin"] = info["origin"]
        current[prefix + "_head" if prefix != "dlc" else "dlc.head"] = info["head"]
        if prefix == "dlc":
            current["dlc.branch"] = info["branch"]
            current["dlc.worktree"] = info["worktree"]
        else:
            current[prefix + "_branch"] = info["branch"]
            current[prefix + "_worktree"] = info["worktree"]
    return current


def _repository_input_path(repository_root: Path, relative: str, label: str) -> Path:
    relative_path = Path(relative)
    if (
        not isinstance(relative, str)
        or not relative.strip()
        or relative_path.is_absolute()
        or any(part in {"", ".", ".."} for part in relative_path.parts)
    ):
        raise ProtectionManagerError(f"Client Whitelist {label} path must be a normalized repository-relative path")
    try:
        root = repository_root.expanduser().resolve(strict=True)
        candidate = root / relative_path
        for component in (candidate, *candidate.parents):
            if component.is_symlink():
                raise ProtectionManagerError(f"symlink in Client Whitelist {label} path: {component}")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
        info = resolved.stat(follow_symlinks=False)
    except ProtectionManagerError:
        raise
    except (OSError, ValueError) as exc:
        raise ProtectionManagerError(f"Client Whitelist {label} path is missing or outside its source repository: {exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ProtectionManagerError(f"Client Whitelist {label} must be a regular file")
    return resolved


def _client_whitelist_candidate_observations(
    manifest: dict[str, Any],
    expanded: Any,
    *,
    output: Path,
    ru_zone: Path,
    whitelist_api_state: Path,
    lifecycle_state_file: Path,
    include_generation_config: bool,
) -> list[Any]:
    observations: list[Any] = []
    if include_generation_config:
        config_path = Path(generation_source_module.CONFIG_FILE).expanduser().absolute()
        _add_client_whitelist_observation(observations, "generation.config", config_path)
    _add_client_whitelist_observation(
        observations, "generation.manifest", manifest["_source_manifest_path"],
        expected_sha256=manifest["_source_manifest_sha256"],
    )

    _add_client_whitelist_observation(
        observations, "source.provider_config", manifest["_source_provider_config_path"],
        expected_sha256=manifest.get("_source_provider_raw_sha256"),
    )
    if manifest.get("_source_override_path"):
        _add_client_whitelist_observation(
            observations, "source.domain_overrides", manifest["_source_override_path"],
            expected_sha256=manifest.get("_source_override_raw_sha256"),
        )

    repository_root = Path(manifest["_source_repository_root"]).expanduser().absolute()
    manual_sources = manifest["client_whitelist"]["_manual_sources"]
    for key, resource_id in (
        ("suffix_domains", "source.manual_suffix_domains"),
        ("exact_domains", "source.manual_exact_domains"),
        ("ipv4_cidrs", "source.manual_ipv4_cidrs"),
    ):
        item = manual_sources[key]
        source_path = _repository_input_path(repository_root, item["path"], resource_id)
        _add_client_whitelist_observation(
            observations, resource_id, source_path, expected_sha256=item["sha256"]
        )

    # The archive/guide fields identify historical reviewed inputs. They are
    # not opened by the current expansion path; their declared digests are
    # already bound by generation.manifest above and retained in context.
    tag_files = expanded.source_metadata.get("dlc_tag_files")
    if not isinstance(tag_files, dict) or not tag_files:
        raise ProtectionManagerError("Client Whitelist expansion did not report the exact DLC tag files it read")
    for tag in sorted(tag_files):
        item = tag_files[tag]
        _add_client_whitelist_observation(
            observations, "dlc.tag." + tag, item["path"], expected_sha256=item["sha256"]
        )

    ru_metadata = expanded.source_metadata.get("ru_zone")
    if isinstance(ru_metadata, dict):
        _add_client_whitelist_observation(
            observations, "ru_zone.ipv4", ru_metadata["path"], expected_sha256=ru_metadata["sha256"]
        )
    else:
        _add_client_whitelist_observation(observations, "ru_zone.ipv4", ru_zone)

    ipv6_zone_path = Path(
        os.environ.get("SD_RU_IPV6_ZONE_FILE", str(SERVER_GUARD_IPV6_ZONE))
    ).expanduser().absolute()
    ipv6_observed, _ipv6_raw = whitelist_candidate_module.observe_file(
        "ru_zone.ipv6", ipv6_zone_path
    )
    if ipv6_observed.state == "present":
        try:
            ipv6_snapshot = load_ru_ipv6_zone(ipv6_zone_path)
        except Exception as exc:
            raise ProtectionManagerError(
                f"IPv6 RU-zone exists but does not pass its source validation: {exc}"
            ) from exc
        if ipv6_snapshot.sha256 != ipv6_observed.sha256:
            raise ProtectionManagerError(
                "IPv6 RU-zone changed while its candidate fingerprint was being prepared"
            )
    observations.append(ipv6_observed)

    implementation_modules = (
        ("implementation.dlc", whitelist_dlc_module),
        ("implementation.candidate_model", whitelist_candidate_module),
        ("implementation.common_models", common_models_module),
        ("implementation.durable_fs", remnawave_api.durable_fs),
        ("implementation.action_contracts", action_contracts_module),
        ("implementation.client_whitelist_actions", client_whitelist_actions_module),
        ("implementation.protection_manager", sys.modules[__name__]),
        ("implementation.remnawave_api", remnawave_api),
        ("implementation.server_guard", server_guard_module),
        ("implementation.template_renderers", whitelist_renderers_module),
        ("implementation.whitelist_api", whitelist_api_module),
        ("implementation.client_protection", client_protection),
        ("implementation.client_lifecycle", client_whitelist_lifecycle),
        ("implementation.subscription_settings", client_protection.subscription_settings),
        ("implementation.generation_source", generation_source_module),
        ("implementation.domain_sources", domain_sources_module),
        ("implementation.source_provider", source_provider_module),
        ("implementation.provider_transaction", source_provider_transaction_module),
    )
    for resource_id, module in implementation_modules:
        _add_client_whitelist_observation(
            observations, resource_id, module.__file__
        )
    _add_client_whitelist_observation(
        observations,
        "implementation.source_auto_update",
        Path(__file__).with_name("source_auto_update.py"),
    )
    # Observed by path: importing the CLI here would recreate the cycle.
    _add_client_whitelist_observation(
        observations,
        "implementation.dlc_cli",
        Path(__file__).with_name("whitelist") / "dlc_cli.py",
    )

    sidecar_path = Path(str(output) + ".manifest.json")
    _add_client_whitelist_observation(observations, "artifact.current", output)
    _add_client_whitelist_observation(observations, "provenance.current", sidecar_path)
    journal_path = whitelist_dlc_module._tx_journal_path(output)
    journal_fingerprint = whitelist_candidate_module.observe_file(
        "artifact.transaction_journal", journal_path
    )[0]
    if journal_fingerprint.state != "absent":
        raise whitelist_dlc_module.WhitelistArtifactRecoveryRequired(
            f"Client Whitelist artifact transaction journal already exists; inspect {journal_path}"
        )
    observations.append(journal_fingerprint)

    _add_client_whitelist_observation(
        observations, "lifecycle.state", lifecycle_state_file
    )
    _add_client_whitelist_observation(
        observations, "panel.subscription_settings_state",
        client_protection.DEFAULT_SUBSCRIPTION_SETTINGS_STATE,
    )
    _add_client_whitelist_observation(
        observations, "panel.whitelist_api_state", whitelist_api_state
    )
    _add_client_whitelist_observation(
        observations, "panel.host_inspector_state", client_protection.DEFAULT_HOST_INSPECTOR_STATE
    )
    _add_client_whitelist_observation(
        observations, "panel.template_selectors", client_protection.DEFAULT_SELECTORS_FILE
    )
    _add_client_whitelist_observation(
        observations, "panel.singbox_sidecar", client_protection.DEFAULT_SIDECAR_FILE
    )
    return observations


def _write_candidate_preview_file(path: Path, raw: bytes) -> None:
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
        0o600,
    )
    try:
        os.fchmod(descriptor, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise ProtectionManagerError("short write while preparing read-only Panel preview candidate")
            view = view[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _preview_candidate_panel(
    artifact_bytes: bytes,
    sidecar_bytes: bytes,
    *,
    candidate_dir: Path,
    whitelist_api_state: Path,
    lifecycle_state_file: Path,
    subscription_api_call_fn: Any = None,
    template_api_call_fn: Any = None,
) -> dict[str, Any]:
    lifecycle = client_whitelist_lifecycle.status(lifecycle_state_file)
    status = lifecycle.get("status")
    if status == "OFF":
        return {
            "active": False,
            "lifecycle_status": "OFF",
            "delivery_fingerprint": _CANDIDATE_NONE,
            "plan_sha256": _CANDIDATE_NONE,
            "formats": [],
            "changed_templates": 0,
            "targets": [],
        }
    if status != "ACTIVE":
        raise ProtectionManagerError(
            f"Client Whitelist candidate preview is blocked while lifecycle state is {status!r}"
        )

    preview_root = Path(tempfile.mkdtemp(prefix=".panel-preview-", dir=str(candidate_dir)))
    os.chmod(preview_root, 0o700)
    try:
        preview_artifact = preview_root / "client-whitelist.txt"
        preview_sidecar = Path(str(preview_artifact) + ".manifest.json")
        _write_candidate_preview_file(preview_artifact, artifact_bytes)
        _write_candidate_preview_file(preview_sidecar, sidecar_bytes)

        explicit_all_formats = lifecycle.get("scope_mode") in {
            "EXPLICIT_ALL_FIVE_FORMATS",
            "ALL_FIVE_FORMATS_INSTALL_PROFILE",
        }
        if explicit_all_formats:
            formats = lifecycle.get("formats")
            if (
                not isinstance(formats, list)
                or set(formats) != set(whitelist_api_module.FORMATS)
                or len(formats) != len(whitelist_api_module.FORMATS)
            ):
                raise ProtectionManagerError("active explicit Client Whitelist lifecycle has an invalid format scope")
            plan = whitelist_api_module.preview_client_whitelist(
                preview_artifact,
                formats=formats,
                state_file=whitelist_api_state,
                host_state_file=client_protection.DEFAULT_HOST_INSPECTOR_STATE,
                selectors_file=client_protection.DEFAULT_SELECTORS_FILE,
                sidecar_file=client_protection.DEFAULT_SIDECAR_FILE,
                api_call_fn=template_api_call_fn,
                expected_candidate_artifact_sha256=hashlib.sha256(artifact_bytes).hexdigest(),
                expected_candidate_sidecar_sha256=hashlib.sha256(sidecar_bytes).hexdigest(),
                enforce_current_sources=False,
            )
            delivery_fingerprint = "EXPLICIT_ALL_FIVE_FORMATS"
        else:
            report = client_protection.preview_active_client_protection(
                preview_artifact,
                subscription_settings_state_file=client_protection.DEFAULT_SUBSCRIPTION_SETTINGS_STATE,
                client_whitelist_state_file=whitelist_api_state,
                host_inspector_state_file=client_protection.DEFAULT_HOST_INSPECTOR_STATE,
                selectors_file=client_protection.DEFAULT_SELECTORS_FILE,
                sidecar_file=client_protection.DEFAULT_SIDECAR_FILE,
                subscription_api_call_fn=subscription_api_call_fn,
                template_api_call_fn=template_api_call_fn,
                expected_candidate_artifact_sha256=hashlib.sha256(artifact_bytes).hexdigest(),
                expected_candidate_sidecar_sha256=hashlib.sha256(sidecar_bytes).hexdigest(),
                enforce_current_sources=False,
            )
            if report.get("status") != "READY":
                reasons = report.get("protection_scope", {}).get("manual_review_reasons", [])
                raise ProtectionManagerError(
                    "active Client Whitelist Panel preview is not ready: "
                    + ("; ".join(str(item) for item in reasons) or str(report.get("status")))
                )
            plan = report.get("client_whitelist_preview")
            delivery_fingerprint = report.get("delivery_fingerprint")

        if (
            not isinstance(plan, dict)
            or not isinstance(plan.get("plan_sha256"), str)
            or len(plan["plan_sha256"]) != 64
            or type(plan.get("total_templates")) is not int
            or type(plan.get("changed_templates")) is not int
        ):
            raise ProtectionManagerError("Panel did not return a digest-bound Client Whitelist template plan")
        if plan["total_templates"] != len(formats if explicit_all_formats else report["protection_scope"]["formats_to_protect"]):
            raise ProtectionManagerError("Panel template preview is incomplete for the confirmed protection scope")
        targets = [
            {
                "format": item.get("format"),
                "uuid": item.get("uuid"),
                "before_sha256": item.get("before_sha256"),
                "after_sha256": item.get("after_sha256"),
            }
            for item in plan.get("templates", [])
            if isinstance(item, dict)
        ]
        return {
            "active": True,
            "lifecycle_status": "ACTIVE",
            "delivery_fingerprint": str(delivery_fingerprint),
            "plan_sha256": plan["plan_sha256"],
            "formats": list(formats if explicit_all_formats else report["protection_scope"]["formats_to_protect"]),
            "changed_templates": plan["changed_templates"],
            "targets": targets,
        }
    finally:
        shutil.rmtree(preview_root, ignore_errors=False)


def preview_whitelist_candidate(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    manifest_path: str | Path = DEFAULT_MANIFEST,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    subscription_api_call_fn: Any = None,
    template_api_call_fn: Any = None,
) -> dict[str, Any]:
    """Capture a digest-bound candidate; no generated artifact or Panel resource is mutated."""
    output_path = Path(output).expanduser().absolute()
    ru_zone_path = Path(ru_zone).expanduser().absolute()
    whitelist_state_path = Path(whitelist_api_state).expanduser().absolute()
    lifecycle_path = Path(lifecycle_state_file).expanduser().absolute()
    _ensure_private_candidate_directory(output_path.parent)
    candidate_dir = _ensure_private_candidate_directory(output_path.parent / ".client-whitelist-candidates")

    default_manifest = Path(manifest_path).expanduser().absolute() == Path(DEFAULT_MANIFEST).expanduser().absolute()
    config_path = Path(generation_source_module.CONFIG_FILE).expanduser().absolute()
    config_before = generation_source_module.read_source_config(config_path)
    if default_manifest:
        generation_context = prepare_generation_source()
        selected_manifest = Path(generation_context["manifest_path"]).expanduser().absolute()
        repository_root = Path(generation_context["repository_root"]).expanduser().absolute()
    else:
        selected_manifest = Path(manifest_path).expanduser().absolute()
        repository_root = selected_manifest.parent.parent.parent.parent
        generation_context = {
            "source": "local",
            "label": "Локальная копия",
            "repository_root": str(repository_root),
            "manifest_path": str(selected_manifest),
            "branch": None,
            "commit": None,
            "snapshot_path": None,
        }

    # This first load determines the checkout lock path. The source/provider
    # locks are then acquired and the manifest is loaded again under those locks.
    preliminary_manifest = load_source_manifest(
        selected_manifest,
        overrides_path=DEFAULT_DOMAIN_SOURCE_FILE,
        provider_config_path=DEFAULT_DOMAIN_PROVIDER_FILE,
        repository_root=repository_root,
    )
    preliminary_repo = Path(
        repo_dir or _active_dlc_repo_dir(preliminary_manifest)
    ).expanduser().absolute()
    preliminary_context = _client_whitelist_candidate_context(
        generation_context, preliminary_manifest, preliminary_repo, output_path, ru_zone_path, lifecycle_path
    )
    lock_paths = _client_whitelist_lock_paths(preliminary_context)

    with whitelist_candidate_module.ordered_lock_lease(lock_paths):
        if default_manifest and generation_source_module.read_source_config(config_path) != config_before:
            raise ProtectionManagerError("Generation source selection changed while the candidate lock set was prepared")
        _verify_generation_snapshot_identity(generation_context)
        manifest = load_source_manifest(
            selected_manifest,
            overrides_path=DEFAULT_DOMAIN_SOURCE_FILE,
            provider_config_path=DEFAULT_DOMAIN_PROVIDER_FILE,
            repository_root=repository_root,
        )
        selected_repo = Path(
            repo_dir or _active_dlc_repo_dir(manifest)
        ).expanduser().absolute()
        if selected_repo != preliminary_repo:
            raise ProtectionManagerError("DLC provider selection changed while the candidate lock set was prepared")
        data_dir = verify_dlc_checkout(selected_repo, manifest)
        dlc_probe = _client_whitelist_git_context(selected_repo)
        if (
            dlc_probe["head"] != manifest["dlc"]["commit"]
            or dlc_probe["worktree"] != "clean"
        ):
            raise ProtectionManagerError("DLC checkout identity changed or is dirty; candidate preview was refused")

        observed_dlc_files: dict[str, dict[str, Any]] = {}
        expanded = expand_client_whitelist(
            manifest,
            data_dir,
            ru_zone_path=ru_zone_path,
            pinned_checkout_verified=True,
            observed_dlc_files=observed_dlc_files,
        )
        artifact_bytes, sidecar_bytes = whitelist_dlc_module.render_expansion_candidate(
            expanded,
            overrides_path=DEFAULT_DOMAIN_SOURCE_FILE,
            expected_manifest=manifest,
        )
        context = _client_whitelist_candidate_context(
            generation_context, manifest, selected_repo, output_path, ru_zone_path, lifecycle_path
        )
        observations = _client_whitelist_candidate_observations(
            manifest,
            expanded,
            output=output_path,
            ru_zone=ru_zone_path,
            whitelist_api_state=whitelist_state_path,
            lifecycle_state_file=lifecycle_path,
            include_generation_config=default_manifest,
        )

    # Do Panel GETs outside local file locks. The exact local candidate bytes
    # are used for the read-only Panel render; after the GETs, all local
    # observations are reacquired and revalidated before the candidate is saved.
    panel_preview = _preview_candidate_panel(
        artifact_bytes,
        sidecar_bytes,
        candidate_dir=candidate_dir,
        whitelist_api_state=whitelist_state_path,
        lifecycle_state_file=lifecycle_path,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
    )
    context.update({
        "panel.active": "true" if panel_preview["active"] else "false",
        "panel.lifecycle_status": panel_preview["lifecycle_status"],
        "panel.delivery_fingerprint": panel_preview["delivery_fingerprint"],
        "panel.plan_sha256": panel_preview["plan_sha256"],
        "panel.formats": json.dumps(panel_preview["formats"], ensure_ascii=False, separators=(",", ":")),
        "panel.changed_templates": str(panel_preview["changed_templates"]),
        "panel.targets": json.dumps(panel_preview["targets"], ensure_ascii=False, sort_keys=True, separators=(",", ":")),
    })
    candidate = whitelist_candidate_module.ClientWhitelistCandidate.build(
        observations,
        artifact_bytes,
        sidecar_bytes,
        context=context,
    )
    action_plan = _client_whitelist_action_plan(candidate)

    with whitelist_candidate_module.ordered_lock_lease(lock_paths):
        current_context = _current_client_whitelist_candidate_context(context)
        whitelist_candidate_module.revalidate_observations(
            candidate,
            current_context=current_context,
        )
        candidate_path = candidate_dir / (candidate.operation_id + ".json")
        whitelist_candidate_module.persist_candidate(candidate_path, candidate)

    return {
        "mode": "READ_ONLY_CLIENT_WHITELIST_CANDIDATE",
        "status": "READY",
        "operation_id": candidate.operation_id,
        "plan_sha256": candidate.plan_sha256,
        "action_plan": action_plan.to_dict(),
        "artifact_sha256": candidate.artifact_sha256,
        "sidecar_sha256": candidate.sidecar_sha256,
        "candidate_file": str(candidate_path),
        "output": str(output_path),
        "suffix_domains": len(expanded.suffix_domains),
        "exact_domains": len(expanded.exact_domains),
        "total_domains": expanded.domain_count,
        "ipv4_cidrs": expanded.cidr_count,
        "ru_zone": expanded.source_metadata.get("ru_zone"),
        "generation_source": _generation_source_details(generation_context),
        "dlc_repository": manifest["dlc"]["repository"],
        "dlc_release": manifest["dlc"]["release"],
        "dlc_commit": manifest["dlc"]["commit"],
        "input_count": len(observations),
        "panel_preview": panel_preview,
        "panel_changed": False,
        "firewall_changed": False,
    }


def _client_whitelist_action_plan(
    candidate: whitelist_candidate_module.ClientWhitelistCandidate,
) -> ActionPlan:
    """Bind the two independently published resources to the existing result contract.

    ActionPlanV3.ResourceObservation is checkout-specific, so Panel templates
    are represented here as an opaque fingerprinted plan target instead of
    being misrepresented as a Git checkout.
    """
    observations = {item.resource_id: item for item in candidate.observations}
    required = {"artifact.current", "provenance.current"}
    if not required.issubset(observations):
        raise ProtectionManagerError("Client Whitelist candidate lacks local publication observations")

    def digest(value: Any) -> str:
        raw = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    local_before = {
        "artifact": observations["artifact.current"].to_dict(),
        "provenance": observations["provenance.current"].to_dict(),
    }
    context = dict(candidate.context)
    panel_state = {
        key: context.get(key, _CANDIDATE_NONE)
        for key in (
            "panel.active",
            "panel.lifecycle_status",
            "panel.delivery_fingerprint",
            "panel.plan_sha256",
            "panel.formats",
            "panel.changed_templates",
            "panel.targets",
        )
    }
    return ActionPlan.build(
        "routing.clientwhitelist.apply",
        targets=(
            PlanTarget(
                "client_whitelist.artifact_pair",
                "managed",
                digest(local_before),
            ),
            PlanTarget(
                "remnawave.subscription_templates",
                "managed",
                digest(panel_state),
            ),
        ),
        preconditions=(
            "Candidate digest " + candidate.plan_sha256,
            "The exact local artifact and provenance observations still match",
            "The reviewed Panel delivery and template plan must remain unchanged",
        ),
        expected_effects=(
            "Publish the exact candidate artifact and provenance bytes",
            "Synchronize only the reviewed Remnawave Subscription Templates",
        ),
        confirmation_required=True,
        operation_id=candidate.operation_id,
        created_at=candidate.created_at,
    )


def _client_whitelist_action_result(
    plan: ActionPlan,
    status: ActionStatus,
    *,
    message_code: str,
    message: str,
    changed: bool,
    resource_outcomes: tuple[ResourceOutcome, ...],
    verified_checks: tuple[str, ...] = (),
    recovery_reference: str | None = None,
) -> dict[str, Any]:
    return ActionResult.build(
        plan,
        status,
        message_code=message_code,
        message=message,
        changed=changed,
        resource_outcomes=resource_outcomes,
        verified_checks=verified_checks,
        recovery_reference=recovery_reference,
    ).to_dict()


def _apply_whitelist_candidate(
    candidate_file: str | Path,
    *,
    confirmed: bool = False,
    expected_plan_sha256: str | None = None,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    subscription_api_call_fn: Any = None,
    template_api_call_fn: Any = None,
) -> dict[str, Any]:
    """Revalidate and publish the exact confirmed bytes, then independently sync Panel."""
    if confirmed is not True:
        raise ProtectionManagerError("Client Whitelist candidate apply requires explicit confirmation")
    candidate = whitelist_candidate_module.load_candidate(candidate_file)
    if (
        not isinstance(expected_plan_sha256, str)
        or expected_plan_sha256 != candidate.plan_sha256
    ):
        raise ProtectionManagerError("Client Whitelist confirmation does not match the persisted candidate digest")

    action_plan = _client_whitelist_action_plan(candidate)

    def action_result(
        status: ActionStatus,
        message_code: str,
        message: str,
        changed: bool,
        outcomes: tuple[ResourceOutcome, ...],
        *,
        checks: tuple[str, ...] = (),
        recovery_reference: str | None = None,
    ) -> dict[str, Any]:
        return _client_whitelist_action_result(
            action_plan,
            status,
            message_code=message_code,
            message=message,
            changed=changed,
            resource_outcomes=outcomes,
            verified_checks=checks,
            recovery_reference=recovery_reference,
        )

    context = dict(candidate.context)
    output_path = Path(context["artifact.path"]).expanduser().absolute()
    artifact_path = output_path
    provenance_path = Path(str(output_path) + ".manifest.json")
    journal_path = whitelist_dlc_module._tx_journal_path(output_path)
    lock_paths = _client_whitelist_lock_paths(context)

    try:
        with whitelist_candidate_module.ordered_lock_lease(lock_paths):
            journal_fingerprint = whitelist_candidate_module.observe_file(
                "artifact.transaction_journal", journal_path
            )[0]
            if journal_fingerprint.state != "absent":
                return {
                    "mode": "RECOVERY_REQUIRED",
                    "status": "RECOVERY_REQUIRED",
                    "operation_id": candidate.operation_id,
                    "plan_sha256": candidate.plan_sha256,
                    "recovery_reference": str(journal_path),
                    "message": "A prior Client Whitelist artifact transaction journal exists; inspect/recover it before retry.",
                    "panel_changed": False,
                    "action_result": action_result(
                        ActionStatus.RECOVERY_REQUIRED,
                        "CLIENT_WHITELIST_RECOVERY_REQUIRED",
                        "A prior local artifact transaction needs recovery before another update.",
                        True,
                        (
                            ResourceOutcome("client_whitelist.artifact_pair", "recovery_required", True, "ARTIFACT_JOURNAL_PENDING", str(journal_path)),
                            ResourceOutcome("remnawave.subscription_templates", "skipped", False, "PANEL_NOT_ATTEMPTED"),
                        ),
                        recovery_reference=str(journal_path),
                    ),
                }

            current_artifact = whitelist_candidate_module.observe_file(
                "artifact.current", artifact_path
            )[0]
            current_sidecar = whitelist_candidate_module.observe_file(
                "provenance.current", provenance_path
            )[0]
            already_published = (
                current_artifact.state == "present"
                and current_artifact.sha256 == candidate.artifact_sha256
                and current_sidecar.state == "present"
                and current_sidecar.sha256 == candidate.sidecar_sha256
            )

            if already_published:
                local_changed = False
                local_digest = candidate.artifact_sha256
            else:
                current_context = _current_client_whitelist_candidate_context(context)
                whitelist_candidate_module.revalidate_observations(
                    candidate,
                    current_context=current_context,
                )
                observation_map = {
                    item.resource_id: item for item in candidate.observations
                }
                before_artifact = observation_map["artifact.current"]
                before_sidecar = observation_map["provenance.current"]
                expected_before = {
                    "artifact": (
                        whitelist_dlc_module._TX_ABSENT
                        if before_artifact.state == "absent"
                        else str(before_artifact.sha256)
                    ),
                    "sidecar": (
                        whitelist_dlc_module._TX_ABSENT
                        if before_sidecar.state == "absent"
                        else str(before_sidecar.sha256)
                    ),
                }
                local_digest = whitelist_dlc_module.publish_expansion_candidate(
                    output_path,
                    candidate.artifact_bytes,
                    candidate.sidecar_bytes,
                    expected_before=expected_before,
                    operation_id=candidate.operation_id,
                    lock_held=True,
                )
                local_changed = True
    except whitelist_dlc_module.WhitelistArtifactRecoveryRequired as exc:
        return {
            "mode": "RECOVERY_REQUIRED",
            "status": "RECOVERY_REQUIRED",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "recovery_reference": str(journal_path),
            "message": str(exc),
            "panel_changed": False,
            "action_result": action_result(
                ActionStatus.RECOVERY_REQUIRED,
                "CLIENT_WHITELIST_RECOVERY_REQUIRED",
                "The local artifact pair needs recovery; its journal and backups were retained.",
                True,
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "recovery_required", True, "ARTIFACT_PAIR_RECOVERY_REQUIRED", str(journal_path)),
                    ResourceOutcome("remnawave.subscription_templates", "skipped", False, "PANEL_NOT_ATTEMPTED"),
                ),
                recovery_reference=str(journal_path),
            ),
        }
    except (whitelist_candidate_module.CandidateError, DLCExpansionError, OSError) as exc:
        return {
            "mode": "FAILED",
            "status": "FAILED",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "error": str(exc),
            "changed": False,
            "panel_changed": False,
            "action_result": action_result(
                ActionStatus.FAILED,
                "CLIENT_WHITELIST_APPLY_FAILED",
                "The confirmed candidate was stale or local publication failed before commit.",
                False,
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "failed", False, "ARTIFACT_PRECONDITION_FAILED"),
                    ResourceOutcome("remnawave.subscription_templates", "skipped", False, "PANEL_NOT_ATTEMPTED"),
                ),
            ),
        }

    local_outcome = {
        "resource": "client_whitelist_artifact_pair",
        "status": "succeeded",
        "changed": local_changed,
        "artifact_sha256": local_digest,
        "sidecar_sha256": candidate.sidecar_sha256,
    }

    observation_map = {
        item.resource_id: item for item in candidate.observations
    }
    lifecycle_observation = observation_map.get("lifecycle.state")
    expected_lifecycle_state_sha256 = (
        lifecycle_observation.sha256
        if lifecycle_observation is not None and lifecycle_observation.state == "present"
        else None
    )

    panel_outcome: dict[str, Any]
    panel_active = context.get("panel.active") == "true"
    if panel_active and expected_lifecycle_state_sha256 is None:
        return {
            "mode": "RECOVERY_REQUIRED",
            "status": "RECOVERY_REQUIRED",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "artifact": local_outcome,
            "panel": {
                "resource": "remnawave_subscription_templates",
                "status": "recovery_required",
                "changed": False,
                "recovery_reference": str(lifecycle_state_file),
                "error": "The confirmed ACTIVE lifecycle had no persisted state fingerprint.",
            },
            "recovery_reference": str(lifecycle_state_file),
            "panel_changed": False,
            "firewall_changed": False,
            "action_result": action_result(
                ActionStatus.RECOVERY_REQUIRED,
                "CLIENT_WHITELIST_RECOVERY_REQUIRED",
                "The local artifact was verified, but the Panel lifecycle checkpoint could not be bound to the confirmed candidate.",
                local_changed,
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                    ResourceOutcome("remnawave.subscription_templates", "recovery_required", True, "PANEL_LIFECYCLE_UNBOUND", str(lifecycle_state_file)),
                ),
                recovery_reference=str(lifecycle_state_file),
            ),
        }
    if not panel_active:
        try:
            latest_status = client_whitelist_lifecycle.status(lifecycle_state_file).get("status")
        except Exception:
            latest_status = "UNKNOWN"
        if latest_status != "OFF":
            panel_outcome = {
                "resource": "remnawave_subscription_templates",
                "status": "failed",
                "changed": False,
                "error": "Lifecycle state changed after a candidate without a Panel plan was confirmed.",
            }
            return {
                "mode": "PARTIAL",
                "status": "PARTIAL",
                "operation_id": candidate.operation_id,
                "plan_sha256": candidate.plan_sha256,
                "artifact": local_outcome,
                "panel": panel_outcome,
                "panel_changed": False,
                "firewall_changed": False,
                "action_result": action_result(
                    ActionStatus.PARTIAL,
                    "CLIENT_WHITELIST_PARTIAL",
                    "The local artifact was verified, but lifecycle state changed before the Panel phase.",
                    local_changed,
                    (
                        ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                        ResourceOutcome("remnawave.subscription_templates", "failed", False, "PANEL_LIFECYCLE_CHANGED"),
                    ),
                ),
            }
        panel_outcome = {
            "resource": "remnawave_subscription_templates",
            "status": "skipped",
            "changed": False,
            "reason": "Client Whitelist lifecycle was OFF in the confirmed candidate.",
        }
        return {
            "mode": "CLIENT_WHITELIST_ARTIFACT_PUBLISHED",
            "status": "VERIFIED",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "artifact": local_outcome,
            "panel": panel_outcome,
            "panel_changed": False,
            "firewall_changed": False,
            "action_result": action_result(
                ActionStatus.VERIFIED,
                "CLIENT_WHITELIST_VERIFIED",
                "The exact local artifact and provenance were published and read back; Panel lifecycle remained OFF.",
                local_changed,
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                    ResourceOutcome("remnawave.subscription_templates", "skipped", False, "PANEL_LIFECYCLE_OFF"),
                ),
                checks=("artifact_sha256_read_back", "provenance_sha256_read_back", "panel_lifecycle_off_revalidated"),
            ),
        }

    try:
        panel_sync = client_protection.sync_active_client_whitelist(
            output_path,
            client_whitelist_state_file=whitelist_api_state,
            lifecycle_state_file=lifecycle_state_file,
            expected_plan_fingerprint=context["panel.plan_sha256"],
            expected_delivery_fingerprint=context["panel.delivery_fingerprint"],
            expected_candidate_artifact_sha256=candidate.artifact_sha256,
            expected_candidate_sidecar_sha256=candidate.sidecar_sha256,
            expected_lifecycle_state_sha256=expected_lifecycle_state_sha256,
            enforce_current_sources=False,
            subscription_api_call_fn=subscription_api_call_fn,
            template_api_call_fn=template_api_call_fn,
        )
        if panel_sync.get("mode") != "SYNCHRONIZED":
            panel_outcome = {
                "resource": "remnawave_subscription_templates",
                "status": "failed",
                "changed": bool(panel_sync.get("panel_changed")),
                "error": str(panel_sync.get("mode") or "Panel sync was not completed"),
            }
            return {
                "mode": "PARTIAL",
                "status": "PARTIAL",
                "operation_id": candidate.operation_id,
                "plan_sha256": candidate.plan_sha256,
                "artifact": local_outcome,
                "panel": panel_outcome,
                "panel_changed": panel_sync.get("panel_changed"),
                "firewall_changed": False,
                "action_result": action_result(
                    ActionStatus.PARTIAL,
                    "CLIENT_WHITELIST_PARTIAL",
                    "The local artifact was verified, but Panel synchronization did not complete.",
                    local_changed or bool(panel_sync.get("panel_changed")),
                    (
                        ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                        ResourceOutcome("remnawave.subscription_templates", "failed", bool(panel_sync.get("panel_changed")), "PANEL_SYNC_NOT_COMPLETED"),
                    ),
                ),
            }
        panel_outcome = {
            "resource": "remnawave_subscription_templates",
            "status": "succeeded",
            "changed": bool(panel_sync.get("panel_changed")),
            "plan_sha256": context["panel.plan_sha256"],
            "delivery_fingerprint": context["panel.delivery_fingerprint"],
            "changed_templates": panel_sync.get("changed_templates", 0),
        }
        return {
            "mode": "CLIENT_WHITELIST_UPDATED_AND_TEMPLATES_SYNCED",
            "status": "VERIFIED",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "artifact": local_outcome,
            "panel": panel_outcome,
            "panel_changed": panel_sync.get("panel_changed"),
            "firewall_changed": False,
            "action_result": action_result(
                ActionStatus.VERIFIED,
                "CLIENT_WHITELIST_VERIFIED",
                "The local artifact, provenance and confirmed Panel template plan were read back and verified.",
                local_changed or bool(panel_sync.get("panel_changed")),
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                    ResourceOutcome("remnawave.subscription_templates", "succeeded", bool(panel_sync.get("panel_changed")), "PANEL_SYNC_VERIFIED"),
                ),
                checks=(
                    "artifact_sha256_read_back",
                    "provenance_sha256_read_back",
                    "panel_template_plan_sha256_revalidated",
                    "panel_delivery_fingerprint_revalidated",
                    "lifecycle_checkpoint_read_back",
                ),
            ),
        }
    except Exception as exc:
        try:
            lifecycle_report = client_whitelist_lifecycle.status(lifecycle_state_file)
            lifecycle_status = lifecycle_report.get("status", "UNKNOWN")
        except Exception:
            lifecycle_status = "UNKNOWN"
        if lifecycle_status in {
            "APPLYING", "DISABLING", "RECOVERY_REQUIRED", "UNKNOWN"
        }:
            return {
                "mode": "RECOVERY_REQUIRED",
                "status": "RECOVERY_REQUIRED",
                "operation_id": candidate.operation_id,
                "plan_sha256": candidate.plan_sha256,
                "artifact": local_outcome,
                "panel": {
                    "resource": "remnawave_subscription_templates",
                    "status": "recovery_required",
                    "changed": None,
                    "recovery_reference": str(lifecycle_state_file),
                    "error": str(exc),
                },
                "recovery_reference": str(lifecycle_state_file),
                "panel_changed": None,
                "firewall_changed": False,
                "action_result": action_result(
                    ActionStatus.RECOVERY_REQUIRED,
                    "CLIENT_WHITELIST_RECOVERY_REQUIRED",
                    "The local artifact is verified, but Panel lifecycle state is uncertain and requires recovery.",
                    True,
                    (
                        ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                        ResourceOutcome("remnawave.subscription_templates", "recovery_required", True, "PANEL_LIFECYCLE_RECOVERY_REQUIRED", str(lifecycle_state_file)),
                    ),
                    recovery_reference=str(lifecycle_state_file),
                ),
            }
        return {
            "mode": "PARTIAL",
            "status": "PARTIAL",
            "operation_id": candidate.operation_id,
            "plan_sha256": candidate.plan_sha256,
            "artifact": local_outcome,
            "panel": {
                "resource": "remnawave_subscription_templates",
                "status": "failed",
                "changed": False,
                "error": str(exc),
            },
            "panel_changed": False,
            "firewall_changed": False,
            "follow_up": "The local artifact is verified and retained. Re-preview the Panel plan before retrying synchronization.",
            "action_result": action_result(
                ActionStatus.PARTIAL,
                "CLIENT_WHITELIST_PARTIAL",
                "The local artifact was verified, but Panel synchronization failed; a fresh Panel preview is required before retry.",
                local_changed,
                (
                    ResourceOutcome("client_whitelist.artifact_pair", "succeeded", local_changed, "ARTIFACT_PAIR_VERIFIED"),
                    ResourceOutcome("remnawave.subscription_templates", "failed", False, "PANEL_SYNC_FAILED"),
                ),
            ),
        }

def apply_whitelist_candidate(
    candidate_file: str | Path,
    *,
    confirmed: bool = False,
    expected_plan_sha256: str | None = None,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    subscription_api_call_fn: Any = None,
    template_api_call_fn: Any = None,
) -> dict[str, Any]:
    """Public Client Whitelist mutation entrypoint: always use the action registry."""
    return client_whitelist_actions_module.dispatch(
        "routing.clientwhitelist.apply",
        "apply",
        manager_module=sys.modules[__name__],
        candidate_file=candidate_file,
        confirmed=confirmed,
        expected_plan_sha256=expected_plan_sha256,
        whitelist_api_state=whitelist_api_state,
        lifecycle_state_file=lifecycle_state_file,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
    )


def update_whitelist_and_templates(
    *,
    repo_dir: str | Path | None = None,
    ru_zone: str | Path = DEFAULT_RU_ZONE,
    output: str | Path = DEFAULT_WHITELIST_OUTPUT,
    whitelist_api_state: str | Path = DEFAULT_WHITELIST_API_STATE,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    confirm_fn: Any = None,
    subscription_api_call_fn: Any = None,
    template_api_call_fn: Any = None,
) -> dict[str, Any]:
    """Preview then apply one exact candidate; never publish without explicit plan confirmation."""
    preview = client_whitelist_actions_module.dispatch(
        "routing.clientwhitelist.apply",
        "preview",
        manager_module=sys.modules[__name__],
        repo_dir=repo_dir,
        ru_zone=ru_zone,
        output=output,
        whitelist_api_state=whitelist_api_state,
        lifecycle_state_file=lifecycle_state_file,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
    )
    if preview.get("status") != "READY":
        return preview
    if confirm_fn is None:
        return {
            "mode": "CONFIRMATION_REQUIRED",
            "status": "READY",
            "preview": preview,
            "operation_id": preview["operation_id"],
            "plan_sha256": preview["plan_sha256"],
            "candidate_file": preview["candidate_file"],
            "artifact_sha256": preview["artifact_sha256"],
            "panel_preview": preview["panel_preview"],
            "panel_changed": False,
            "firewall_changed": False,
        }
    if confirm_fn(preview) is not True:
        return {
            "mode": "CANCELLED",
            "status": "CANCELLED",
            "operation_id": preview["operation_id"],
            "plan_sha256": preview["plan_sha256"],
            "candidate_file": preview["candidate_file"],
            "panel_changed": False,
            "firewall_changed": False,
        }
    result = client_whitelist_actions_module.dispatch(
        "routing.clientwhitelist.apply",
        "apply",
        manager_module=sys.modules[__name__],
        candidate_file=preview["candidate_file"],
        confirmed=True,
        expected_plan_sha256=preview["plan_sha256"],
        whitelist_api_state=whitelist_api_state,
        lifecycle_state_file=lifecycle_state_file,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
    )
    result["preview"] = {
        "operation_id": preview["operation_id"],
        "plan_sha256": preview["plan_sha256"],
        "candidate_file": preview["candidate_file"],
        "input_count": preview["input_count"],
        "panel_preview": preview["panel_preview"],
    }
    return result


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
                raise ProtectionManagerError(_operator_text("Active source provider manifest is unavailable.", "Манифест активного источника доменов недоступен."))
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
    parser = argparse.ArgumentParser(description=_operator_text(
        "Manage Client Whitelist, routing protections and local generation sources.",
        "Управление Client Whitelist, защитой маршрутизации и локальными источниками генерации."
    ))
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
            "prepare-dlc-action",
            "prepare-dlc-stage",
            "client-source-preview",
            "client-build",
            "client-update",
            "client-reconcile-state",
            "client-recovery-resolve",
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
            if isinstance(result, ActionResult):
                print_json(result.to_dict())
                return result.exit_code
        elif args.action == "source-provider-show":
            result = show_domain_source_provider()
        elif args.action == "source-provider-select":
            result = select_domain_source_provider()
            if isinstance(result, ActionResult):
                print_json(result.to_dict())
                return result.exit_code
        elif args.action == "generation-source-show":
            result = generation_source_summary()
        elif args.action == "generation-source-set":
            if not args.generation_source:
                raise ProtectionManagerError(_operator_text("generation-source-set requires github or local.", "Для generation-source-set допустимы только github или local."))
            if os.geteuid() != 0:
                raise ProtectionManagerError(_operator_text(
                    "generation-source-set requires root privileges.",
                    "generation-source-set требует прав root."
                ))
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError(_operator_text(
                    "generation-source-set requires an interactive TTY for explicit confirmation.",
                    "generation-source-set требует интерактивного терминала для явного подтверждения."
                ))
            plan = source_selection_plan(args.generation_source)
            print_json({"action_plan": plan.to_dict()})
            print(_operator_text(
                f"\nChange Client Whitelist generation source to: {args.generation_source}.",
                f"\nИзменить источник генерации Client Whitelist на: {args.generation_source}."
            ))
            answer = input(_operator_text(
                "Apply this exact plan? [y/N]: ",
                "Применить именно этот план? [y/N]: "
            )).strip().lower()
            if answer not in {"y", "yes"}:
                result = ActionResult.build(
                    plan, ActionStatus.CANCELLED,
                    message_code="GENERATION_SOURCE_CANCELLED",
                    message="No changes were made.",
                )
                print_json(result.to_dict())
                return result.exit_code
            try:
                result = apply_source_selection(plan)
            except GenerationSourceStalePlan as exc:
                result = ActionResult.build(
                    plan, ActionStatus.FAILED,
                    message_code="GENERATION_SOURCE_PLAN_STALE",
                    message="The generation-source configuration changed after preview; no changes were applied.",
                )
            except GenerationSourceRecoveryRequired as exc:
                result = ActionResult.build(
                    plan, ActionStatus.RECOVERY_REQUIRED,
                    message_code="GENERATION_SOURCE_RECOVERY_REQUIRED",
                    message="The configuration was replaced but final verification failed; manual inspection is required.", changed=True,
                    recovery_reference="generation-source-config",
                )
            except Exception as exc:
                result = ActionResult.build(
                    plan, ActionStatus.FAILED,
                    message_code="GENERATION_SOURCE_APPLY_FAILED",
                    message="The generation-source configuration could not be updated; no successful verification is available.",
                )
            print_json(result.to_dict())
            return result.exit_code
        elif args.action == "prepare-dlc-action":
            if os.geteuid() != 0:
                raise ProtectionManagerError(_operator_text(
                    "prepare-dlc-action requires root privileges.",
                    "prepare-dlc-action требует прав root."
                ))
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError(_operator_text(
                    "prepare-dlc-action is TUI-only and requires an interactive TTY.",
                    "prepare-dlc-action доступен только из TUI и требует интерактивного терминала."
                ))

            plan = dlc_prepare.build_routing_dlc_prepare_plan()
            target_owners = {item.resource_id: item.ownership for item in plan.targets}
            print_json({"action_plan": plan.to_dict()})
            print(_operator_text(
                "\nThe operation prepares two independent resources:",
                "\nОперация подготавливает два независимых ресурса:"
            ))
            for resource in plan.resources:
                state = getattr(resource.observed_state, "value", str(resource.observed_state))
                owner = target_owners.get(resource.resource_id, "unknown")
                print(
                    f"  - {resource.resource_id}: {state}; owner={owner}; "
                    f"commit={resource.desired_commit}; target={resource.target_path}"
                )
            print(_operator_text(
                "\nNo whitelist artifact, Panel template, Config Profile or firewall rules will be changed.",
                "\nАртефакт Whitelist, шаблоны Panel, Config Profile и правила firewall изменяться не будут."
            ))
            answer = input(_operator_text(
                "Apply this exact plan? [y/N]: ",
                "Применить именно этот план? [y/N]: "
            )).strip().lower()
            if answer not in {"y", "yes"}:
                result = ActionResult.build(
                    plan, ActionStatus.CANCELLED,
                    message_code="ROUTING_DLC_PREPARE_CANCELLED",
                    message="No changes were made.",
                )
            else:
                result = dlc_prepare.execute_routing_dlc_prepare(plan)
            print_json(result.to_dict())
            return result.exit_code
        elif args.action == "prepare-dlc-stage":
            # Installer-stage entrypoint. Prepares the same digest-bound plan as the
            # TUI action; consent was given at the stage boundary, and only local
            # pinned source checkouts change. No TTY: stage stdout is logged via tee.
            if os.geteuid() != 0:
                raise ProtectionManagerError(_operator_text(
                    "prepare-dlc-stage requires root privileges.",
                    "prepare-dlc-stage требует прав root."
                ))
            plan = dlc_prepare.build_routing_dlc_prepare_plan()
            print_json({"action_plan": plan.to_dict()})
            result = dlc_prepare.execute_routing_dlc_prepare(plan)
            print_json(result.to_dict())
            return result.exit_code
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
                require_lifecycle_off=True,
            )
        elif args.action == "client-update":
            # This legacy menu action is kept root/TTY-gated until its dispatcher migration.
            if os.geteuid() != 0:
                raise ProtectionManagerError("client-update requires root privileges")
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError("client-update requires an interactive TTY")
            def confirm_exact_candidate(candidate_preview: dict[str, Any]) -> bool:
                print_json({
                    "mode": "CLIENT_WHITELIST_CONFIRMATION_PREVIEW",
                    "operation_id": candidate_preview["operation_id"],
                    "plan_sha256": candidate_preview["plan_sha256"],
                    "artifact_sha256": candidate_preview["artifact_sha256"],
                    "sidecar_sha256": candidate_preview["sidecar_sha256"],
                    "suffix_domains": candidate_preview["suffix_domains"],
                    "exact_domains": candidate_preview["exact_domains"],
                    "total_domains": candidate_preview["total_domains"],
                    "ipv4_cidrs": candidate_preview["ipv4_cidrs"],
                    "generation_source": candidate_preview["generation_source"],
                    "dlc_repository": candidate_preview["dlc_repository"],
                    "dlc_release": candidate_preview["dlc_release"],
                    "dlc_commit": candidate_preview["dlc_commit"],
                    "input_count": candidate_preview["input_count"],
                    "panel_preview": candidate_preview["panel_preview"],
                    "candidate_file": candidate_preview["candidate_file"],
                })
                answer = input(_operator_text(
                    "Apply this exact Client Whitelist candidate? [y/N]: ",
                    "Применить именно этот candidate Client Whitelist? [y/N]: ",
                )).strip().lower()
                return answer in {"y", "yes"}

            result = update_whitelist_and_templates(
                repo_dir=args.repo_dir,
                ru_zone=args.ru_zone,
                output=args.output,
                whitelist_api_state=args.whitelist_api_state,
                lifecycle_state_file=args.lifecycle_state,
                confirm_fn=confirm_exact_candidate,
            )
            print_json(result)
            if result.get("mode") == "RECOVERY_REQUIRED":
                return 2
            if result.get("mode") == "PARTIAL":
                return 3
            if result.get("mode") == "CANCELLED":
                return 130
            if result.get("mode") == "FAILED":
                return 1
            return 0
        elif args.action == "client-recovery-resolve":
            if os.geteuid() != 0:
                raise ProtectionManagerError("Client Whitelist operator recovery resolution requires root.")
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError("Client Whitelist operator recovery resolution requires an interactive TTY.")
            base_preview = client_whitelist_lifecycle.preview_recovery(
                client_whitelist_state_file=args.whitelist_api_state,
                sidecar_file=WHITELIST_SIDECAR_FILE,
                state_file=args.lifecycle_state,
            )
            print_json(base_preview)
            if base_preview.get("status") != "RECOVERY_REQUIRED":
                raise ProtectionManagerError("There is no blocked recovery inventory requiring operator preservation.")
            print("Resources:")
            for item in base_preview.get("resources", []):
                print(
                    f"  {item.get('resource')} | {item.get('classification')} | "
                    f"sha256={item.get('current_sha256') or 'UNAVAILABLE'}"
                )
            resource_id = input("Exact resource ID to preserve: ").strip()
            reason = input("Reason for preserving this third-party value (1-512 chars): ").strip()
            preview = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.preservethirdparty",
                "preview",
                manager_module=sys.modules[__name__],
                resource_id=resource_id,
                reason=reason,
                action="PRESERVE_THIRD",
                client_whitelist_state_file=args.whitelist_api_state,
                sidecar_file=WHITELIST_SIDECAR_FILE,
                state_file=args.lifecycle_state,
            )
            if preview.get("status") != "READY":
                print_json(preview)
                raise ProtectionManagerError("Operator preservation preview is blocked.")
            print_json(preview)
            confirmation = input(
                "Type PRESERVE THIRD to record this exact digest without changing Panel/Sidecar: "
            ).strip()
            if confirmation != "PRESERVE THIRD":
                print("Operator preservation cancelled; no changes made.")
                return 130
            result = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.preservethirdparty",
                "apply",
                manager_module=sys.modules[__name__],
                action_plan=preview["action_plan"],
                resource_id=resource_id,
                reason=reason,
                confirmed=True,
                expected_plan_sha256=preview["plan_sha256"],
                client_whitelist_state_file=args.whitelist_api_state,
                sidecar_file=WHITELIST_SIDECAR_FILE,
                state_file=args.lifecycle_state,
            )
            print_json(result)
            return 0 if result.get("status") == "PRESERVED" else 1
        elif args.action == "client-reconcile-state":
            preview = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.reconcile",
                "preview",
                client_whitelist_state_file=args.whitelist_api_state,
                state_file=args.lifecycle_state,
            )
            print_json(preview)
            if preview.get("status") == "NO_CHANGE":
                return 0
            if preview.get("status") != "READY":
                return 1
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ProtectionManagerError(_operator_text(
                    "client-reconcile-state requires an interactive TTY for explicit confirmation.",
                    "client-reconcile-state требует интерактивного терминала для явного подтверждения."
                ))
            print(_operator_text(
                "\nThis operation updates only the local Lifecycle checkpoint. It does not PATCH Remnawave templates, modify the Sing-box sidecar, or change nftables. The original pre-enable template baseline is preserved.",
                "\nОперация изменит только локальное состояние Lifecycle. Шаблоны Remnawave, sidecar Sing-box и nftables не изменяются. Исходная конфигурация до включения Whitelist сохраняется."
            ))
            answer = input(_operator_text(
                "Type RECONCILE to adopt the verified current Client Whitelist rules: ",
                "Введите RECONCILE, чтобы принять проверенные текущие правила Whitelist: "
            )).strip()
            if answer != "RECONCILE":
                print_json({
                    "mode": "CANCELLED",
                    "status": "ACTIVE",
                    "panel_changed": False,
                    "firewall_changed": False,
                })
                return 130
            result = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.reconcile",
                "apply",
                confirmed=True,
                action_plan=preview["action_plan"],
                expected_plan_sha256=preview["plan_sha256"],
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
                raise ProtectionManagerError(_operator_text("--profile-name is required for Server Guard preview.", "Для предпросмотра Server Guard требуется указать --profile-name."))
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
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
