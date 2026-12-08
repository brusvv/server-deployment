#!/usr/bin/env python3
"""Read-only readiness check for the MTProxyL-managed WEB + Selfmask HAProxy layout.

The MTProxyL settings file is parsed as data. It is never sourced or executed.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
SECTION_RE = re.compile(r"^\s*(frontend|backend)\s+(\S+)\s*(?:#.*)?$")

REQUIRED_SECTIONS = {
    ("frontend", "mtproxyl_public"),
    ("frontend", "mtproxyl_selfmask"),
    ("frontend", "mtproxyl_web"),
    ("backend", "mtproxyl_mtproto"),
    ("backend", "mtproxyl_web_tls"),
    ("backend", "mtproxyl_site"),
    ("backend", "mtproxyl_static"),
}


class Readiness:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passes: list[str] = []

    def check(self, ok: bool, label: str, detail: str) -> None:
        line = f"[{'PASS' if ok else 'BLOCK'}] {label}: {detail}"
        print(line)
        (self.passes if ok else self.failures).append(line)

    def finish(self) -> int:
        if self.failures:
            print(
                f"MTProxyL WEB + Selfmask HAProxy readiness: NOT READY "
                f"({len(self.failures)} blocker(s), {len(self.passes)} passed check(s))"
            )
            return 1
        print(
            f"MTProxyL WEB + Selfmask HAProxy readiness: READY "
            f"({len(self.passes)} checks passed)"
        )
        return 0


def read_settings(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(f"not a regular non-symlink file: {path}")
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = SETTING_RE.fullmatch(line)
        if match:
            values[match.group(1)] = next(
                value for value in match.groups()[1:] if value is not None
            )
    return values


def split_domains(raw: str) -> list[str]:
    return [item for item in re.split(r"[\s,]+", raw.strip()) if item]


def normalized_domain(value: str, label: str, result: Readiness) -> str:
    value = value.strip().rstrip(".")
    valid = bool(DOMAIN_RE.fullmatch(value))
    result.check(valid, f"{label} syntax", value if value else "value is empty")
    return value.lower() if valid else ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", required=True, type=pathlib.Path)
    parser.add_argument("--config", required=True, type=pathlib.Path)
    parser.add_argument("--web-domain", required=True)
    parser.add_argument("--selfmask-domain", required=True)
    parser.add_argument("--remnawave-sni-domains", default="")
    parser.add_argument("--panel-domain", default="")
    parser.add_argument("--subscription-domain", default="")
    parser.add_argument("--selfsteal-domain", default="")
    args = parser.parse_args()

    result = Readiness()
    try:
        settings = read_settings(args.settings)
    except (OSError, UnicodeError) as exc:
        result.check(False, "MTProxyL settings", str(exc))
        return result.finish()

    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("WEB_ENABLED", "true"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        result.check(
            actual.lower() == expected,
            key,
            f"expected {expected!r}, found {actual!r}",
        )

    configured_selfmask = normalized_domain(
        args.selfmask_domain, "domains.env SELFMASK_DOMAIN", result
    )
    saved_selfmask = normalized_domain(
        settings.get("SELFMASK_DOMAIN", ""), "MTProxyL SELFMASK_DOMAIN", result
    )
    result.check(
        bool(configured_selfmask) and configured_selfmask == saved_selfmask,
        "Selfmask domain agreement",
        f"domains.env={configured_selfmask or '<invalid>'}; "
        f"MTProxyL={saved_selfmask or '<invalid>'}",
    )

    configured_web = normalized_domain(args.web_domain, "domains.env WEB_DOMAIN", result)
    saved_web_raw = settings.get("WEB_DOMAIN", "").strip()
    if not saved_web_raw and saved_selfmask:
        saved_web_raw = f"web.{saved_selfmask}"
    saved_web = normalized_domain(saved_web_raw, "MTProxyL effective WEB domain", result)
    result.check(
        bool(configured_web) and configured_web == saved_web,
        "WEB domain agreement",
        f"domains.env={configured_web or '<invalid>'}; "
        f"MTProxyL={saved_web or '<invalid>'}",
    )

    remnawave_raw = split_domains(args.remnawave_sni_domains)
    remnawave: set[str] = set()
    for domain in remnawave_raw:
        normalized = normalized_domain(domain, "REMNAWAVE_SNI_DOMAINS entry", result)
        if normalized:
            if normalized in remnawave:
                result.check(False, "Remnawave SNI uniqueness", f"duplicate domain {domain}")
            remnawave.add(normalized)
    result.check(
        bool(remnawave),
        "Remnawave SNI allowlist",
        "contains at least one hostname" if remnawave else "list is empty",
    )

    required_remnawave = {
        label: value.strip().lower().rstrip(".")
        for label, value in (
            ("PANEL_DOMAIN", args.panel_domain),
            ("SUBSCRIPTION_DOMAIN", args.subscription_domain),
            ("SELFSTEAL_DOMAIN (Node)", args.selfsteal_domain),
        )
        if value.strip()
    }
    for label, domain in required_remnawave.items():
        valid = bool(DOMAIN_RE.fullmatch(domain))
        result.check(valid, f"{label} syntax", domain if valid else "invalid hostname")
        if valid:
            result.check(
                domain in remnawave,
                f"{label} routed to Xray",
                f"{domain} {'is' if domain in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS",
            )

    if configured_web:
        result.check(
            configured_web not in remnawave,
            "WEB SNI separation",
            "WEB_DOMAIN is outside REMNAWAVE_SNI_DOMAINS",
        )
    if configured_selfmask:
        result.check(
            configured_selfmask not in remnawave,
            "Selfmask SNI separation",
            "SELFMASK_DOMAIN is outside REMNAWAVE_SNI_DOMAINS",
        )
    result.check(
        bool(configured_web and configured_selfmask and configured_web != configured_selfmask),
        "WEB / Selfmask separation",
        "WEB_DOMAIN and SELFMASK_DOMAIN are distinct",
    )

    try:
        if args.config.is_symlink() or not args.config.is_file():
            raise OSError(f"not a regular non-symlink file: {args.config}")
        config_text = args.config.read_text(encoding="utf-8")
        sections = {
            (match.group(1), match.group(2))
            for line in config_text.splitlines()
            if (match := SECTION_RE.match(line))
        }
        missing = sorted(REQUIRED_SECTIONS - sections)
        missing_web_backend = not (
            ("backend", "mtproxyl_web") in sections
            or ("backend", "mtproxyl_web_backend") in sections
        )
        result.check(
            not missing and not missing_web_backend,
            "MTProxyL HAProxy config structure",
            "required WEB, Selfmask, MTProto and public frontends are present"
            if not missing and not missing_web_backend
            else "missing sections: "
            + ", ".join(f"{kind} {name}" for kind, name in missing + ([("backend", "mtproxyl_web|mtproxyl_web_backend")] if missing_web_backend else [])),
        )
    except (OSError, UnicodeError) as exc:
        result.check(False, "MTProxyL HAProxy config", str(exc))

    return result.finish()


if __name__ == "__main__":
    sys.exit(main())
