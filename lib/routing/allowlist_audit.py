#!/usr/bin/env python3
"""Interactive DNS audit and operator-managed exclusions for Server Guard ALLOW."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from routing import dns_preflight
from routing import allowlist_decisions
from routing.server_guard import DEFAULT_SOURCE_FILE, ServerGuardError, load_guard_source


def _message(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def _default_state_file() -> Path:
    return Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment")) / "routing" / "allowlist-decisions.json"


def _status_payload(source_path: Path, state_file: Path) -> dict:
    source = load_guard_source(source_path, include_removed=True)
    removed = set(allowlist_decisions.load_removed_domains(
        state_file, source.manifest_sha256, source.allow_domains
    ))
    active = [domain for domain in source.allow_domains if domain not in removed]
    return {
        "mode": "READ_ONLY_ALLOWLIST_DECISIONS",
        "source_file": str(source_path),
        "manifest_sha256": source.manifest_sha256,
        "source_domains": list(source.allow_domains),
        "active_domains": active,
        "removed_domains": sorted(removed),
        "active_count": len(active),
        "removed_count": len(removed),
        "panel_changed": False,
        "firewall_changed": False,
    }


def _classify(report: dns_preflight.DomainReport) -> str:
    if report.status == dns_preflight.RESOLVED:
        return "OK"
    if report.status == dns_preflight.NXDOMAIN:
        return "NXDOMAIN"
    if report.status == dns_preflight.NODATA:
        return "NO_ADDRESS"
    return "UNVERIFIED"


def _describe(report: dns_preflight.DomainReport) -> str:
    if report.status == dns_preflight.RESOLVED:
        return _message("DNS resolves", "DNS разрешается")
    if report.status == dns_preflight.NXDOMAIN:
        return _message("Apex name does not exist (NXDOMAIN)", "Apex-домен не существует (NXDOMAIN)")
    if report.status == dns_preflight.NODATA:
        return _message("No A or AAAA addresses (NODATA)", "Нет адресов A и AAAA (NODATA)")
    details = f"A={report.a_status}, AAAA={report.aaaa_status}"
    return _message(f"DNS could not be verified ({details})", f"DNS не удалось подтвердить ({details})")


def _print_report(report: dns_preflight.DomainReport, removed: bool) -> None:
    state = _message("EXCLUDED", "ИСКЛЮЧЁН") if removed else _classify(report)
    print(f"[{state}] {report.domain}")
    print(f"       A: {report.a_status}; AAAA: {report.aaaa_status}")
    if report.ipv4:
        print("       IPv4: " + ", ".join(report.ipv4))
    if report.ipv6:
        print("       IPv6: " + ", ".join(report.ipv6))
    for item in report.resolver_results:
        print(f"       {item.resolver} {item.qtype}: {item.status} (attempts={item.attempts})")
    print("       " + _describe(report))


def _prompt_decision(report: dns_preflight.DomainReport, is_removed: bool, input_fn=input) -> str:
    if is_removed:
        print(_message("This domain is currently excluded from the generated ALLOW rule.",
                       "Сейчас этот домен исключён из формируемого правила ALLOW."))
        print(_message("  1. Keep excluded", "  1. Оставить исключённым"))
        print(_message("  2. Restore to ALLOW", "  2. Вернуть в ALLOW"))
    else:
        print(_message("  1. Keep in ALLOW", "  1. Оставить в ALLOW"))
        print(_message("  2. Remove from ALLOW", "  2. Убрать из ALLOW"))
    print(_message("  3. Retry DNS check", "  3. Повторить DNS-проверку"))
    print(_message("  4. Skip for now", "  4. Пропустить"))
    while True:
        choice = input_fn(_message("Choose [1-4]: ", "Выбор [1-4]: ")).strip()
        if choice in {"1", "2", "3", "4"}:
            return choice
        print(_message("Enter 1, 2, 3 or 4.", "Введи 1, 2, 3 или 4."))


def _print_progress(index: int, total: int, decisions: dict[str, int]) -> None:
    percent = 100 if total == 0 else round(index * 100 / total)
    width = 20
    filled = width if total == 0 else round(width * index / total)
    bar = "#" * filled + "-" * (width - filled)
    print(_message(
        f"Progress [{bar}] {index}/{total} ({percent}%) | kept: {decisions['kept']}; excluded: {decisions['excluded']}; restored: {decisions['restored']}; skipped: {decisions['skipped']}",
        f"Прогресс [{bar}] {index}/{total} ({percent}%) | оставлено: {decisions['kept']}; исключено: {decisions['excluded']}; восстановлено: {decisions['restored']}; пропущено: {decisions['skipped']}",
    ))


def audit(source_path: Path, state_file: Path, *, input_fn=input, interactive: bool = True) -> dict:
    source = load_guard_source(source_path, include_removed=True)
    removed = set(allowlist_decisions.load_removed_domains(
        state_file, source.manifest_sha256, source.allow_domains
    ))
    reports = dns_preflight.lookup_many(source.allow_domains, dns_preflight.lookup)
    total = len(source.allow_domains)
    status_counts = {"OK": 0, "NO_ADDRESS": 0, "NXDOMAIN": 0, "UNVERIFIED": 0}
    for report in reports.values():
        status_counts[_classify(report)] += 1
    print(_message("=== Server Guard ALLOW DNS audit ===", "=== DNS-аудит Server Guard ALLOW ==="))
    print(_message(
        f"Domains: {total}; currently excluded: {len(removed)}",
        f"Всего доменов: {total}; уже исключено: {len(removed)}",
    ))
    print(_message(
        f"DNS results: OK {status_counts['OK']} | NODATA {status_counts['NO_ADDRESS']} | NXDOMAIN {status_counts['NXDOMAIN']} | UNVERIFIED {status_counts['UNVERIFIED']}",
        f"Результаты DNS: OK {status_counts['OK']} | NODATA {status_counts['NO_ADDRESS']} | NXDOMAIN {status_counts['NXDOMAIN']} | UNVERIFIED {status_counts['UNVERIFIED']}",
    ))
    pending_removed = set(removed)
    pending_changes = False
    decisions = {"kept": 0, "excluded": 0, "restored": 0, "skipped": 0}
    # Hide healthy active domains; review uncertain results and excluded domains.
    candidates = [domain for domain in source.allow_domains if reports[domain].status != dns_preflight.RESOLVED or domain in pending_removed]
    decisions["kept"] = sum(1 for domain in source.allow_domains if reports[domain].status == dns_preflight.RESOLVED and domain not in pending_removed)
    if not candidates:
        print(_message("No suspicious domains found; all active domains resolve.", "Подозрительных доменов нет: все активные домены разрешаются."))
    else:
        print(_message(f"Review queue: {len(candidates)}; healthy active domains hidden: {decisions['kept']}.", f"На проверку: {len(candidates)}; исправные активные домены скрыты: {decisions['kept']}."))
    for index, domain in enumerate(candidates, start=1):
        report = reports[domain]
        print()
        print(_message(f"[Review {index:02d}/{len(candidates):02d} | {(index * 100) // len(candidates):3d}%] {domain}", f"[Проверка {index:02d}/{len(candidates):02d} | {(index * 100) // len(candidates):3d}%] {domain}"))
        _print_report(report, domain in pending_removed)
        if not interactive:
            _print_progress(index, len(candidates), decisions)
            continue
        while True:
            try:
                choice = _prompt_decision(report, domain in pending_removed, input_fn)
            except KeyboardInterrupt:
                print(_message("Cancelled; no decisions were saved.", "Отменено; решения не сохранены."))
                return {"cancelled": True, "saved": False}
            if choice == "3":
                print(_message("Retrying DNS lookup...", "Повторная DNS-проверка..."))
                report = dns_preflight.lookup(domain)
                reports[domain] = report
                _print_report(report, domain in pending_removed)
                if report.status == dns_preflight.RESOLVED and domain not in pending_removed:
                    decisions["kept"] += 1
                    break
                continue
            if choice == "4":
                decisions["skipped"] += 1
                break
            if choice == "1":
                decisions["excluded" if domain in pending_removed else "kept"] += 1
                break
            if choice == "2":
                if domain in pending_removed:
                    pending_removed.remove(domain)
                    pending_changes = True
                    decisions["restored"] += 1
                    print(_message("Domain will be restored to ALLOW.", "Домен будет возвращён в ALLOW."))
                else:
                    try:
                        confirmation = input_fn(_message("Type REMOVE to exclude this domain: ", "Введи REMOVE, чтобы исключить домен: ")).strip()
                    except KeyboardInterrupt:
                        print(_message("Cancelled; no decisions were saved.", "Отменено; решения не сохранены."))
                        return {"cancelled": True, "saved": False}
                    if confirmation == "REMOVE":
                        pending_removed.add(domain)
                        pending_changes = True
                        decisions["excluded"] += 1
                        print(_message("Domain will be removed from ALLOW.", "Домен будет исключён из ALLOW."))
                    else:
                        decisions["kept"] += 1
                        print(_message("Removal not confirmed; domain remains in ALLOW.", "Удаление не подтверждено; домен остаётся в ALLOW."))
                break
        _print_progress(index, len(candidates), decisions)
    if pending_changes:
        try:
            saved = allowlist_decisions.save_removed_domains(
                state_file, source.manifest_sha256, source.allow_domains, pending_removed
            )
        except allowlist_decisions.AllowlistDecisionError as exc:
            print(_message("ERROR: ", "ОШИБКА: ") + str(exc), file=sys.stderr)
            return {"cancelled": False, "saved": False, "error": str(exc)}
    else:
        saved = tuple(sorted(removed))
    final_status_counts = {"OK": 0, "NO_ADDRESS": 0, "NXDOMAIN": 0, "UNVERIFIED": 0}
    for report in reports.values():
        final_status_counts[_classify(report)] += 1
    print()
    print(_message("Final DNS summary:", "Итог по DNS:"))
    print(_message(
        f"Resolved: {final_status_counts['OK']}; no A/AAAA: {final_status_counts['NO_ADDRESS']}; NXDOMAIN: {final_status_counts['NXDOMAIN']}; unverified: {final_status_counts['UNVERIFIED']}.",
        f"Разрешаются: {final_status_counts['OK']}; нет A/AAAA: {final_status_counts['NO_ADDRESS']}; NXDOMAIN: {final_status_counts['NXDOMAIN']}; не подтверждены: {final_status_counts['UNVERIFIED']}.",
    ))
    return {
        "cancelled": False,
        "saved": pending_changes,
        "active_domains": [item for item in source.allow_domains if item not in set(saved)],
        "removed_domains": list(saved),
        "checked": len(reports),
        "dns_status_counts": final_status_counts,
        "reviewed": len(candidates),
        "panel_changed": False,
        "firewall_changed": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_message(
        "Audit Server Guard ALLOW domains and manage local exclusions.",
        "Проверка доменов Server Guard ALLOW и управление локальными исключениями.",
    ))
    parser.add_argument("action", choices=("audit", "status"))
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_FILE))
    parser.add_argument("--state-file", default=str(_default_state_file()))
    parser.add_argument("--json", action="store_true", help="print a machine-readable read-only DNS report")
    args = parser.parse_args(argv)
    source_path, state_file = Path(args.source), Path(args.state_file)
    try:
        if args.action == "status":
            result = _status_payload(source_path, state_file)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(_message("Active ALLOW domains:", "Активные домены ALLOW:"))
                for domain in result["active_domains"]:
                    print("  [ALLOW] " + domain)
                for domain in result["removed_domains"]:
                    print("  [EXCLUDED] " + domain)
            return 0
        if args.json:
            source = load_guard_source(source_path, include_removed=True)
            removed = set(allowlist_decisions.load_removed_domains(
                state_file, source.manifest_sha256, source.allow_domains
            ))
            reports = dns_preflight.lookup_many(source.allow_domains, dns_preflight.lookup)
            print(json.dumps({
                "mode": "READ_ONLY_ALLOWLIST_DNS_AUDIT",
                "domains": [{
                    "domain": r.domain, "status": r.status,
                    "a_status": r.a_status, "aaaa_status": r.aaaa_status,
                    "ipv4": list(r.ipv4), "ipv6": list(r.ipv6),
                    "excluded": r.domain in removed,
                    "resolver_results": [item.as_dict() for item in r.resolver_results],
                } for r in reports.values()],
                "panel_changed": False, "firewall_changed": False,
            }, ensure_ascii=False, indent=2))
            return 0
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print(_message(
                "Interactive audit requires a terminal; use --json for read-only output.",
                "Интерактивный аудит требует терминал; для отчёта только для чтения используй --json.",
            ), file=sys.stderr)
            return 10
        result = audit(source_path, state_file)
        if result.get("cancelled"):
            return 130
        if not result.get("saved"):
            print(_message("No ALLOW decisions were changed.", "Решения ALLOW не изменялись."))
        else:
            print(_message("Operator ALLOW decisions saved locally.", "Решения оператора ALLOW сохранены локально."))
        print(_message(
            f"Active: {len(result.get('active_domains', []))}; excluded: {len(result.get('removed_domains', []))}.",
            f"Активно: {len(result.get('active_domains', []))}; исключено: {len(result.get('removed_domains', []))}.",
        ))
        print(_message(
            "Run the Server Guard preview/apply separately to publish the updated ALLOW rule.",
            "Для публикации обновлённого правила ALLOW отдельно запусти preview/apply Server Guard.",
        ))
        return 0
    except (ServerGuardError, allowlist_decisions.AllowlistDecisionError, OSError) as exc:
        print(_message("ERROR: ", "ОШИБКА: ") + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
