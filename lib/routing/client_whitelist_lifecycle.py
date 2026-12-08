#!/usr/bin/env python3
"""Reversible lifecycle manager for Remnawave Client Whitelist templates."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from typing import Any, Callable

import remnawave_api
from routing import subscription_settings
from routing.whitelist import api as whitelist_api

DEFAULT_STATE_FILE = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "client-whitelist-lifecycle.json"
)
STATE_SCHEMA = 1
STATE_KIND = "server-deployment-client-whitelist-lifecycle"


class ClientWhitelistLifecycleError(RuntimeError):
    """Client Whitelist lifecycle operation cannot proceed safely."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _artifact_sha256(path: str | Path) -> str:
    target = Path(path)
    try:
        if target.is_symlink() or not target.is_file():
            raise ClientWhitelistLifecycleError(
                f"generated Client Whitelist artifact is not a regular file: {target}"
            )
        return hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot read generated Client Whitelist artifact {target}: {exc}"
        ) from exc


def _load_state(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any] | None:
    target = Path(path)
    if not target.exists():
        whitelist_api._reject_symlink_components(target)
        return None
    document = whitelist_api._read_private_json(target, "Client Whitelist lifecycle state")
    checksum = document.get("state_sha256")
    unsigned = {key: value for key, value in document.items() if key != "state_sha256"}
    if (
        document.get("schema_version") != STATE_SCHEMA
        or document.get("kind") != STATE_KIND
        or not isinstance(checksum, str)
        or checksum != whitelist_api._sha256(unsigned)
    ):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist lifecycle state has an unsupported schema or checksum mismatch"
        )
    status = document.get("status")
    if status not in {"OFF", "APPLYING", "ACTIVE", "DISABLING", "RECOVERY_REQUIRED"}:
        raise ClientWhitelistLifecycleError("Client Whitelist lifecycle state has an invalid status")
    return document


def _write_state(path: str | Path, state: dict[str, Any]) -> None:
    unsigned = {key: value for key, value in state.items() if key != "state_sha256"}
    document = deepcopy(unsigned)
    document["state_sha256"] = whitelist_api._sha256(unsigned)
    whitelist_api._atomic_private_json(Path(path), document)


def _remove_state(path: str | Path) -> None:
    target = Path(path)
    whitelist_api._reject_symlink_components(target)
    try:
        if target.exists():
            if target.is_symlink() or not target.is_file():
                raise ClientWhitelistLifecycleError(
                    "Client Whitelist lifecycle state destination is not a regular file"
                )
            target.unlink()
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot remove Client Whitelist lifecycle state: {exc}"
        ) from exc


def status(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any]:
    state = _load_state(path)
    if state is None:
        return {
            "mode": "CLIENT_WHITELIST_LIFECYCLE_STATUS",
            "status": "OFF",
            "state_file": str(path),
            "managed_template_count": 0,
        }
    templates = state.get("templates", [])
    return {
        "mode": "CLIENT_WHITELIST_LIFECYCLE_STATUS",
        "status": state["status"],
        "state_file": str(path),
        "managed_template_count": len(templates) if isinstance(templates, list) else 0,
        "formats": state.get("formats", []),
        "scope_mode": state.get("scope_mode"),
        "artifact_sha256": state.get("artifact_sha256"),
        "delivery_fingerprint": state.get("delivery_fingerprint"),
        "updated_at": state.get("updated_at"),
        "recovery_required": state["status"] == "RECOVERY_REQUIRED",
        "panel_changed": False,
    }


def _panel_and_plan(
    expanded_list_path: str | Path,
    formats: list[str],
    *,
    client_whitelist_state_file: str | Path,
    host_inspector_state_file: str | Path,
    selectors_file: str | Path,
    sidecar_file: str | Path,
    template_api_call_fn: Callable | None,
) -> tuple[dict[str, Any], whitelist_api.WhitelistPlan]:
    data = whitelist_api.load_generated_expansion(expanded_list_path)
    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    selectors = whitelist_api.load_template_selectors(selectors_file)
    discovered = whitelist_api.discover_templates(
        panel,
        selectors=selectors,
        formats=formats,
        api_call_fn=template_api_call_fn,
    )
    plan = whitelist_api.build_plan(
        panel,
        data,
        discovered,
        formats=formats,
        sidecar_file=sidecar_file,
        host_state_file=host_inspector_state_file,
        xray_proxy_tag=whitelist_api.load_xray_proxy_tag(selectors_file),
        api_call_fn=template_api_call_fn,
    )
    return panel, plan


def _target(record: dict[str, Any]) -> whitelist_api.DiscoveredTemplate:
    return whitelist_api.DiscoveredTemplate(
        format=record["format"],
        uuid=record["uuid"],
        name=record["name"],
        template_type=record["template_type"],
    )


def _read_payload(
    panel: dict[str, Any],
    record: dict[str, Any],
    *,
    api_call_fn: Callable | None,
) -> dict[str, Any]:
    template = whitelist_api._get_template(
        panel, _target(record), api_call_fn=api_call_fn
    )
    field = record["field"]
    if field not in template:
        raise ClientWhitelistLifecycleError(
            f"{record['format']} template {record['uuid']} no longer contains {field}"
        )
    return {field: deepcopy(template[field])}


def _verify_records(
    panel: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    sidecar_file: str | Path,
    managed_sidecar: dict[str, Any],
    managed_sidecar_existed: bool,
    api_call_fn: Callable | None,
) -> list[str]:
    conflicts: list[str] = []
    for record in records:
        try:
            current = _read_payload(panel, record, api_call_fn=api_call_fn)
            if current != record.get("managed_payload"):
                conflicts.append(
                    f"{record.get('format')}/{record.get('name')}: template content changed outside Client Whitelist"
                )
        except Exception as exc:
            conflicts.append(f"{record.get('format')}/{record.get('name')}: {exc}")
    sidecar_path = Path(sidecar_file)
    try:
        current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
        current_exists = sidecar_path.exists()
        if current_sidecar != managed_sidecar or current_exists != managed_sidecar_existed:
            conflicts.append("Sing-box ownership sidecar changed outside Client Whitelist")
    except Exception as exc:
        conflicts.append(f"Sing-box ownership sidecar cannot be verified: {exc}")
    return conflicts


def _new_record(
    operation: whitelist_api.TemplateOperation,
    original_payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "format": operation.target.format,
        "template_type": operation.target.template_type,
        "name": operation.target.name,
        "uuid": operation.target.uuid,
        "field": operation.field,
        "original_payload": deepcopy(original_payload),
        "original_sha256": whitelist_api._sha256(original_payload),
        "managed_payload": deepcopy(operation.after_payload),
        "managed_sha256": whitelist_api._sha256(operation.after_payload),
    }


def enable_or_update(
    expanded_list_path: str | Path,
    *,
    confirmed: bool = False,
    expected_delivery_fingerprint: str | None = None,
    expected_plan_fingerprint: str | None = None,
    formats_override: list[str] | None = None,
    scope_mode_override: str = "EXPLICIT_ALL_FIVE_FORMATS",
    subscription_settings_state_file: str | Path = subscription_settings.DEFAULT_STATE_FILE,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    host_inspector_state_file: str | Path = whitelist_api.DEFAULT_HOST_INSPECTOR_STATE_FILE,
    selectors_file: str | Path = whitelist_api.DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    state_file: str | Path = DEFAULT_STATE_FILE,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Enable or update Client Whitelist while retaining the first pre-enable state."""
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("enabling Client Whitelist requires explicit confirmation")
    client_protection = None
    if formats_override is not None:
        formats = list(formats_override)
        if (
            not formats
            or any(item not in whitelist_api.FORMATS for item in formats)
            or len(set(formats)) != len(formats)
        ):
            raise ClientWhitelistLifecycleError(
                "formats_override must be a unique supported format subset"
            )
        if expected_delivery_fingerprint not in (None, "EXPLICIT_ALL_FIVE_FORMATS"):
            raise ClientWhitelistLifecycleError(
                "explicit format mode does not accept a Response Rules fingerprint"
            )
        expected_delivery_fingerprint = "EXPLICIT_ALL_FIVE_FORMATS"
        scope_mode = scope_mode_override
    else:
        if not isinstance(expected_delivery_fingerprint, str) or len(expected_delivery_fingerprint) != 64:
            raise ClientWhitelistLifecycleError(
                "enable requires the delivery fingerprint from a displayed read-only preview"
            )
        # Imported here to avoid a module-level cycle with client_protection.py.
        from routing import client_protection as protection_module

        client_protection = protection_module
        _settings_panel, settings = client_protection._load_settings_snapshot(
            subscription_settings_state_file,
            api_call_fn=subscription_api_call_fn,
        )
        scope = client_protection.resolve_protection_scope(settings)
        if client_protection._fingerprint(settings) != expected_delivery_fingerprint:
            raise ClientWhitelistLifecycleError(
                "Subscription Settings changed after preview; run preview again"
            )
        if not scope["apply_allowed"]:
            raise ClientWhitelistLifecycleError(
                "Client Whitelist is blocked pending Response Rules mapping: "
                + "; ".join(scope["manual_review_reasons"])
            )
        formats = scope["formats_to_protect"]
        scope_mode = scope["scope_mode"]
        if not formats:
            raise ClientWhitelistLifecycleError(
                "no format-specific client templates are reachable; no template will be patched"
            )

    previous_state = _load_state(state_file)
    if previous_state and previous_state["status"] not in {"OFF", "ACTIVE"}:
        raise ClientWhitelistLifecycleError(
            f"cannot enable while lifecycle state is {previous_state['status']}; inspect recovery first"
        )
    active_state = previous_state if previous_state and previous_state["status"] == "ACTIVE" else None

    panel, plan = _panel_and_plan(
        expanded_list_path,
        formats,
        client_whitelist_state_file=client_whitelist_state_file,
        host_inspector_state_file=host_inspector_state_file,
        selectors_file=selectors_file,
        sidecar_file=sidecar_file,
        template_api_call_fn=template_api_call_fn,
    )
    if (
        not isinstance(expected_plan_fingerprint, str)
        or len(expected_plan_fingerprint) != 64
    ):
        raise ClientWhitelistLifecycleError(
            "enable requires the exact template plan fingerprint from the displayed preview"
        )
    actual_plan_fingerprint = plan.summary()["plan_sha256"]
    if actual_plan_fingerprint != expected_plan_fingerprint:
        raise ClientWhitelistLifecycleError(
            "Subscription Templates or Sing-box ownership state changed after preview; run preview again"
        )
    sidecar_path = Path(sidecar_file)
    current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
    current_sidecar_exists = sidecar_path.exists()

    old_records = active_state.get("templates", []) if active_state else []
    old_by_format = {
        record["format"]: record for record in old_records
        if isinstance(record, dict) and isinstance(record.get("format"), str)
    }
    if active_state:
        conflicts = _verify_records(
            panel,
            old_records,
            sidecar_file=sidecar_file,
            managed_sidecar=active_state["managed_sidecar"],
            managed_sidecar_existed=active_state["managed_sidecar_existed"],
            api_call_fn=template_api_call_fn,
        )
        if conflicts:
            raise ClientWhitelistLifecycleError(
                "cannot update Client Whitelist because managed state diverged: "
                + "; ".join(conflicts)
            )
        if current_sidecar != active_state["managed_sidecar"] or current_sidecar_exists != active_state["managed_sidecar_existed"]:
            raise ClientWhitelistLifecycleError("Sing-box ownership state changed; refusing update")

    records_by_uuid = {
        record["uuid"]: deepcopy(record) for record in old_records
        if isinstance(record, dict) and isinstance(record.get("uuid"), str)
    }
    for operation in plan.operations:
        previous = old_by_format.get(operation.target.format)
        if previous and previous["uuid"] != operation.target.uuid:
            raise ClientWhitelistLifecycleError(
                f"{operation.target.format} template selection changed while Whitelist is active; disable first"
            )
        original = previous["original_payload"] if previous else operation.before_payload
        records_by_uuid[operation.target.uuid] = _new_record(operation, original)

    records = sorted(records_by_uuid.values(), key=lambda item: whitelist_api.FORMATS.index(item["format"]))
    if active_state:
        baseline_sidecar = deepcopy(active_state["baseline_sidecar"])
        baseline_sidecar_existed = active_state["baseline_sidecar_existed"]
        created_at = active_state["created_at"]
    else:
        baseline_sidecar = deepcopy(plan.previous_sidecar)
        baseline_sidecar_existed = current_sidecar_exists
        created_at = _now()

    intended = {
        "schema_version": STATE_SCHEMA,
        "kind": STATE_KIND,
        "status": "APPLYING",
        "created_at": created_at,
        "updated_at": _now(),
        "artifact_sha256": _artifact_sha256(expanded_list_path),
        "delivery_fingerprint": expected_delivery_fingerprint,
        "plan_sha256": actual_plan_fingerprint,
        "scope_mode": scope_mode,
        "formats": [record["format"] for record in records],
        "templates": records,
        "baseline_sidecar": baseline_sidecar,
        "baseline_sidecar_existed": baseline_sidecar_existed,
        "managed_sidecar": deepcopy(plan.next_sidecar),
        "managed_sidecar_existed": current_sidecar_exists or plan.next_sidecar != plan.previous_sidecar,
    }
    _write_state(state_file, intended)

    def verify_before_patch() -> None:
        if client_protection is not None:
            _latest_panel, latest_settings = client_protection._load_settings_snapshot(
                subscription_settings_state_file,
                api_call_fn=subscription_api_call_fn,
            )
            if client_protection._fingerprint(latest_settings) != expected_delivery_fingerprint:
                raise ClientWhitelistLifecycleError(
                    "Subscription Settings changed while the plan was being prepared; no template PATCH was attempted"
                )
        if whitelist_api.load_singbox_sidecar(sidecar_path) != plan.previous_sidecar or sidecar_path.exists() != current_sidecar_exists:
            raise ClientWhitelistLifecycleError(
                "Sing-box ownership sidecar changed while the plan was being prepared"
            )
        if active_state:
            conflicts = _verify_records(
                panel,
                old_records,
                sidecar_file=sidecar_file,
                managed_sidecar=active_state["managed_sidecar"],
                managed_sidecar_existed=active_state["managed_sidecar_existed"],
                api_call_fn=template_api_call_fn,
            )
            if conflicts:
                raise ClientWhitelistLifecycleError("; ".join(conflicts))

    try:
        result = whitelist_api._apply_plan(
            panel,
            plan,
            sidecar_file=sidecar_file,
            sidecar_existed=current_sidecar_exists,
            backup_dir=backup_dir,
            api_call_fn=template_api_call_fn,
            before_apply_check=verify_before_patch,
        )
        conflicts = _verify_records(
            panel,
            records,
            sidecar_file=sidecar_file,
            managed_sidecar=plan.next_sidecar,
            managed_sidecar_existed=sidecar_path.exists(),
            api_call_fn=template_api_call_fn,
        )
        if conflicts:
            raise ClientWhitelistLifecycleError(
                "post-apply verification failed: " + "; ".join(conflicts)
            )
        intended["status"] = "ACTIVE"
        intended["updated_at"] = _now()
        intended["managed_sidecar_existed"] = sidecar_path.exists()
        _write_state(state_file, intended)
    except BaseException as exc:
        # Keep the prior lifecycle checkpoint only when every template is back
        # at its expected pre-operation state. Otherwise preserve a recovery marker.
        if active_state:
            conflicts = _verify_records(
                panel,
                old_records,
                sidecar_file=sidecar_file,
                managed_sidecar=active_state["managed_sidecar"],
                managed_sidecar_existed=active_state["managed_sidecar_existed"],
                api_call_fn=template_api_call_fn,
            )
        else:
            conflicts = []
            for operation in plan.operations:
                temporary_record = {
                    "format": operation.target.format,
                    "template_type": operation.target.template_type,
                    "name": operation.target.name,
                    "uuid": operation.target.uuid,
                    "field": operation.field,
                }
                try:
                    if _read_payload(panel, temporary_record, api_call_fn=template_api_call_fn) != operation.before_payload:
                        conflicts.append(f"{operation.target.format}: rollback state differs from original")
                except Exception as read_exc:
                    conflicts.append(f"{operation.target.format}: {read_exc}")
            if whitelist_api.load_singbox_sidecar(sidecar_path) != plan.previous_sidecar or sidecar_path.exists() != current_sidecar_exists:
                conflicts.append("Sing-box ownership sidecar rollback differs from original")
        if not conflicts:
            if active_state:
                _write_state(state_file, active_state)
            else:
                _remove_state(state_file)
        else:
            intended["status"] = "RECOVERY_REQUIRED"
            intended["updated_at"] = _now()
            intended["recovery_details"] = conflicts
            _write_state(state_file, intended)
        raise ClientWhitelistLifecycleError(str(exc)) from exc

    return {
        "mode": "CLIENT_WHITELIST_ENABLED" if not active_state else "CLIENT_WHITELIST_UPDATED",
        "status": "ACTIVE",
        "formats": [record["format"] for record in records],
        "scope_mode": scope_mode,
        "template_apply": result,
        "state_file": str(state_file),
        "panel_changed": bool(result.get("applied")),
    }


def enable_all_formats(
    expanded_list_path: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    """Install-time Extended+ entrypoint: protect all five supported formats."""
    kwargs["formats_override"] = list(whitelist_api.FORMATS)
    kwargs["scope_mode_override"] = "ALL_FIVE_FORMATS_INSTALL_PROFILE"
    kwargs["expected_delivery_fingerprint"] = "EXPLICIT_ALL_FIVE_FORMATS"
    return enable_or_update(expanded_list_path, **kwargs)


def preview_disable(
    *,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    state = _load_state(state_file)
    if state is None or state["status"] == "OFF":
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
            "status": "ALREADY_OFF",
            "can_disable": False,
            "templates": [],
            "panel_changed": False,
        }
    if state["status"] != "ACTIVE":
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
            "status": state["status"],
            "can_disable": False,
            "conflicts": [f"lifecycle state is {state['status']}; recovery is required"],
            "templates": [],
            "panel_changed": False,
        }
    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    conflicts = _verify_records(
        panel,
        state["templates"],
        sidecar_file=sidecar_file,
        managed_sidecar=state["managed_sidecar"],
        managed_sidecar_existed=state["managed_sidecar_existed"],
        api_call_fn=template_api_call_fn,
    )
    return {
        "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
        "status": "READY" if not conflicts else "CONFLICT",
        "can_disable": not conflicts,
        "formats": state["formats"],
        "templates": [
            {
                "format": item["format"],
                "name": item["name"],
                "uuid": item["uuid"],
                "restore_sha256": item["original_sha256"],
                "current_expected_sha256": item["managed_sha256"],
            }
            for item in state["templates"]
        ],
        "conflicts": conflicts,
        "state_sha256": state["state_sha256"],
        "panel_changed": False,
    }


def disable(
    *,
    confirmed: bool = False,
    expected_state_sha256: str | None = None,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("disabling Client Whitelist requires explicit confirmation")
    state = _load_state(state_file)
    if state is None or state["status"] != "ACTIVE":
        raise ClientWhitelistLifecycleError("Client Whitelist is not in an ACTIVE state")
    if expected_state_sha256 != state.get("state_sha256"):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist state changed after disable preview; run preview again"
        )

    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    conflicts = _verify_records(
        panel,
        state["templates"],
        sidecar_file=sidecar_file,
        managed_sidecar=state["managed_sidecar"],
        managed_sidecar_existed=state["managed_sidecar_existed"],
        api_call_fn=template_api_call_fn,
    )
    if conflicts:
        raise ClientWhitelistLifecycleError(
            "disable blocked to protect manual changes: " + "; ".join(conflicts)
        )

    backup = whitelist_api._backup_path(backup_dir)
    whitelist_api._atomic_private_json(
        backup,
        {
            "schema_version": 1,
            "kind": "server-deployment-client-whitelist-disable",
            "created_at": _now(),
            "templates": [
                {
                    "format": item["format"],
                    "template_type": item["template_type"],
                    "name": item["name"],
                    "uuid": item["uuid"],
                    "current_managed_payload": item["managed_payload"],
                    "restore_payload": item["original_payload"],
                }
                for item in state["templates"]
            ],
            "managed_sidecar": state["managed_sidecar"],
            "baseline_sidecar": state["baseline_sidecar"],
        },
    )

    disabling = deepcopy(state)
    disabling["status"] = "DISABLING"
    disabling["updated_at"] = _now()
    _write_state(state_file, disabling)

    attempted: list[dict[str, Any]] = []
    try:
        for record in state["templates"]:
            current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            if current != record["managed_payload"]:
                raise ClientWhitelistLifecycleError(
                    f"{record['format']} template changed immediately before restore"
                )
            attempted.append(record)
            body = {"uuid": record["uuid"], **record["original_payload"]}
            whitelist_api._api_call(
                panel,
                "PATCH",
                whitelist_api.TEMPLATE_LIST_PATH,
                body,
                api_call_fn=template_api_call_fn,
            )
            restored = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            if restored != record["original_payload"]:
                raise ClientWhitelistLifecycleError(
                    f"{record['format']} template restore read-back mismatch"
                )

        whitelist_api._restore_sidecar(
            Path(sidecar_file),
            state["baseline_sidecar"],
            existed_before=state["baseline_sidecar_existed"],
        )
        current_sidecar = whitelist_api.load_singbox_sidecar(Path(sidecar_file))
        if current_sidecar != state["baseline_sidecar"] or Path(sidecar_file).exists() != state["baseline_sidecar_existed"]:
            raise ClientWhitelistLifecycleError("Sing-box ownership sidecar restore read-back mismatch")
    except BaseException as exc:
        rollback_errors: list[str] = []
        for record in reversed(attempted):
            try:
                current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
                if current != record["managed_payload"]:
                    whitelist_api._api_call(
                        panel,
                        "PATCH",
                        whitelist_api.TEMPLATE_LIST_PATH,
                        {"uuid": record["uuid"], **record["managed_payload"]},
                        api_call_fn=template_api_call_fn,
                    )
                    verified = _read_payload(panel, record, api_call_fn=template_api_call_fn)
                    if verified != record["managed_payload"]:
                        raise ClientWhitelistLifecycleError("managed template rollback read-back mismatch")
            except Exception as rollback_exc:
                rollback_errors.append(f"{record['format']}: {rollback_exc}")
        try:
            whitelist_api._restore_sidecar(
                Path(sidecar_file),
                state["managed_sidecar"],
                existed_before=state["managed_sidecar_existed"],
            )
        except Exception as sidecar_exc:
            rollback_errors.append(f"sidecar: {sidecar_exc}")
        if rollback_errors:
            disabling["status"] = "RECOVERY_REQUIRED"
            disabling["recovery_details"] = rollback_errors
        else:
            disabling["status"] = "ACTIVE"
        disabling["updated_at"] = _now()
        _write_state(state_file, disabling)
        raise ClientWhitelistLifecycleError(
            f"Client Whitelist disable failed; recovery backup: {backup}; "
            f"rollback errors: {rollback_errors or 'none'}; cause: {exc}"
        ) from exc

    off_state = {
        "schema_version": STATE_SCHEMA,
        "kind": STATE_KIND,
        "status": "OFF",
        "created_at": state["created_at"],
        "updated_at": _now(),
        "last_disabled_at": _now(),
        "last_formats": state["formats"],
        "last_backup": str(backup),
        "formats": [],
        "templates": [],
        "artifact_sha256": None,
        "delivery_fingerprint": None,
        "scope_mode": None,
        "baseline_sidecar": {},
        "baseline_sidecar_existed": False,
        "managed_sidecar": {},
        "managed_sidecar_existed": False,
    }
    _write_state(state_file, off_state)
    return {
        "mode": "CLIENT_WHITELIST_DISABLED",
        "status": "OFF",
        "restored_formats": state["formats"],
        "backup": str(backup),
        "state_file": str(state_file),
        "panel_changed": bool(state["templates"]),
    }


__all__ = [
    "ClientWhitelistLifecycleError",
    "DEFAULT_STATE_FILE",
    "status",
    "enable_or_update",
    "enable_all_formats",
    "preview_disable",
    "disable",
]
