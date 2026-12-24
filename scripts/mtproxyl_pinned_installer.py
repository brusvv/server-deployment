#!/usr/bin/env python3
"""Create a temporary copy of the pinned upstream installer with a hard archive digest check."""
from __future__ import annotations

import argparse
import pathlib
import re
import shlex
import sys

ANCHOR = """    got=$(sha256sum "${tmp}/a.tar.gz" | awk '{print $1}')"""
PIN_CHECK = """    [[ "${MTPROXYL_EXPECTED_ARCHIVE_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] || {
        echo "  ERROR: missing pinned MTProxyL archive SHA-256" >&2
        rm -rf "$tmp"
        return 2
    }
    [ "$got" = "$MTPROXYL_EXPECTED_ARCHIVE_SHA256" ] || {
        echo "  ERROR: archive does not match the reviewed MTProxyL SHA-256 pin" >&2
        rm -rf "$tmp"
        return 2
    }"""


class InstallerPatchError(ValueError):
    """Raised when the expected upstream installer anchor is absent or ambiguous."""


def patch_installer(source: str, expected_sha256: str) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise InstallerPatchError("expected archive digest must be 64 lowercase hexadecimal characters")
    count = source.count(ANCHOR)
    if count != 1:
        raise InstallerPatchError(f"expected exactly one archive checksum anchor, found {count}")
    return source.replace(ANCHOR, ANCHOR + "\n" + PIN_CHECK, 1)


ENGINE_HOOK_ANCHOR = "done\n_bot_files=$(sed -n"
ENGINE_HOOK = """done
if [[ -n "${MTPROXYL_BINENGINE_PATCHER:-}" ]]; then
    python3 "${MTPROXYL_BINENGINE_PATCHER}" \\
        --patch-binengine "${_INSTALL_ROOT}/lib/binengine.sh" \\
        --resolver-path "${MTPROXYL_TELEMT_RESOLVER:-/opt/server-deployment/scripts/telemt_release_discovery.py}" || {
        echo "  ERROR: could not patch Telemt latest-version and checksum resolver" >&2
        exit 1
    }
fi
_bot_files=$(sed -n"""

LATEST_FUNCTION_RE = re.compile(
    r"^binengine_latest_version\(\) \{.*?^\}",
    re.MULTILINE | re.DOTALL,
)
DEFAULT_TELEMT_RESOLVER = "/opt/server-deployment/scripts/telemt_release_discovery.py"

LATEST_FUNCTION_TEMPLATE = """binengine_latest_version() {
    local _resolver=@@RESOLVER@@ _repo="${TELEMT_GITHUB:-telemt/telemt}"
    if [[ "$_repo" != "telemt/telemt" ]]; then
        log_error "Only the official Telemt repository telemt/telemt is allowed"
        return 1
    fi
    if [[ ! -r "$_resolver" ]]; then
        log_error "Telemt release resolver is missing: $_resolver"
        return 1
    fi
    python3 "$_resolver" --latest --format tag
}"""

FETCH_FUNCTION_TEMPLATE = """_binengine_fetch_into() {
    local _dir="$1" _ver="$2" _asset="$3"
    local _resolver=@@RESOLVER@@ _pin _tag _commit _sha _source _base _url
    local _sidecar _want _name _extra _got _found _out _detected

    if [[ "${TELEMT_GITHUB:-telemt/telemt}" != "telemt/telemt" ]]; then
        log_error "Only the official Telemt repository telemt/telemt is allowed"
        return 1
    fi
    [[ "$_asset" =~ ^telemt-(x86_64(-v3)?|aarch64)-linux-(gnu|musl)\\.tar\\.gz$ ]] || {
        log_error "Unsupported Telemt release asset name: $_asset"
        return 1
    }
    [[ -r "$_resolver" ]] || {
        log_error "Telemt release resolver is missing: $_resolver"
        return 1
    }
    _pin=$(python3 "$_resolver" --resolve-version "$_ver" --asset "$_asset" --format pin) || {
        log_error "Could not resolve a stable official Telemt release and immutable asset pin"
        return 1
    }
    IFS=$'\\t' read -r _tag _commit _sha _source <<< "$_pin"
    [[ "$_tag" =~ ^v?(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$ ]] || {
        log_error "Telemt release resolver returned a malformed tag"
        return 1
    }
    [[ "$_commit" =~ ^[0-9a-f]{40}$ && "$_sha" =~ ^[0-9a-f]{64}$ ]] || {
        log_error "Telemt release resolver returned a malformed commit or SHA-256 pin"
        return 1
    }
    case "$_source" in
        github_releases_api|github_atom+github_api_tag|github_atom+git_smart_http|git_smart_http|github_releases_api+git_smart_http) ;;
        *) log_error "Telemt release resolver returned an unknown discovery source"; return 1 ;;
    esac

    _base="https://github.com/telemt/telemt/releases/download/${_tag}"
    _url="${_base}/${_asset}"
    log_info "Pinned Telemt ${_tag}; commit ${_commit}; discovery source ${_source}"

    # The checksum sidecar is mandatory. The API/fallback pin and sidecar
    # must agree before the archive is even downloaded.
    if ! curl -fsSL --proto '=https' --proto-redir '=https' \\
        --connect-timeout 20 --max-time 45 --retry 2 --max-filesize 4096 \\
        "${_url}.sha256" -o "${_dir}/a.sha256"; then
        log_error "Official Telemt SHA-256 sidecar is unavailable; refusing unverified binary"
        return 1
    fi
    _sidecar=$(tr -d '\\r' < "${_dir}/a.sha256")
    [[ "$_sidecar" != *$'\\n'* ]] || {
        log_error "Telemt SHA-256 sidecar contains multiple lines"
        return 1
    }
    read -r _want _name _extra <<< "$_sidecar"
    _name="${_name#\\*}"
    [[ "$_want" =~ ^[0-9a-f]{64}$ && -z "${_extra:-}" ]] || {
        log_error "Telemt SHA-256 sidecar has an invalid format"
        return 1
    }
    [[ -z "$_name" || "$_name" == "$_asset" ]] || {
        log_error "Telemt SHA-256 sidecar names a different asset"
        return 1
    }
    [[ "$_want" == "$_sha" ]] || {
        log_error "Telemt sidecar SHA-256 differs from the release metadata pin"
        return 1
    }

    log_info "Downloading ${_asset} (${_tag})..."
    if ! curl -fsSL --proto '=https' --proto-redir '=https' \\
        --connect-timeout 20 --max-time 600 --retry 3 --retry-delay 3 \\
        --max-filesize 209715200 "$_url" -o "${_dir}/a.tar.gz"; then
        log_error "Could not download official Telemt release asset ${_tag}"
        return 1
    fi
    _got=$(sha256sum "${_dir}/a.tar.gz" | awk '{print $1}') || return 1
    [[ "$_got" == "$_sha" ]] || {
        log_error "Telemt archive SHA-256 mismatch; refusing extraction"
        return 1
    }
    log_success "Telemt archive SHA-256 verified"

    python3 - "$_dir/a.tar.gz" "$_dir/telemt" <<'PY'
import os
import pathlib
import shutil
import sys
import tarfile

archive_path, destination = sys.argv[1], sys.argv[2]
try:
    with tarfile.open(archive_path, "r:gz") as archive:
        candidates = []
        for member in archive.getmembers():
            path = pathlib.PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("archive contains an absolute or parent-relative path")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise ValueError("archive contains a link or special file")
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError("archive contains an unsupported member type")
            if path.name == "telemt":
                if member.size <= 0 or member.size > 200 * 1024 * 1024:
                    raise ValueError("Telemt binary size is outside the accepted bounds")
                candidates.append(member)
        if len(candidates) != 1:
            raise ValueError("archive must contain exactly one regular telemt binary")
        source = archive.extractfile(candidates[0])
        if source is None:
            raise ValueError("could not read Telemt binary from verified archive")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(destination, flags, 0o700)
        with os.fdopen(fd, "wb") as output:
            shutil.copyfileobj(source, output)
except (OSError, tarfile.TarError, ValueError) as exc:
    print("Telemt archive extraction rejected: " + str(exc), file=sys.stderr)
    raise SystemExit(1)
PY
    [[ -f "$_dir/telemt" && ! -L "$_dir/telemt" ]] || {
        log_error "Verified Telemt archive did not produce a regular binary"
        return 1
    }
    chmod 0755 "$_dir/telemt"
    _binengine_elf_arch_ok "${_dir}/telemt" || {
        log_error "Telemt binary architecture does not match this host"
        return 1
    }
    _out=$(timeout 10 "${_dir}/telemt" --version 2>&1) || {
        log_error "Verified Telemt binary did not execute its --version check"
        return 1
    }
    _detected=$(grep -Eo '[0-9]+\\.[0-9]+\\.[0-9]+' <<< "$_out" | head -1)
    [[ -n "$_detected" && "$_detected" == "${_tag#v}" ]] || {
        log_error "Telemt binary version does not match the pinned release tag"
        return 1
    }
}"""

def _render_resolver_function(template: str, resolver_path: str) -> str:
    path = pathlib.Path(resolver_path)
    if not path.is_absolute() or any(ch in str(path) for ch in ("\n", "\r", "\x00")):
        raise InstallerPatchError("Telemt resolver path must be an absolute safe path")
    return template.replace("@@RESOLVER@@", shlex.quote(str(path)))



def patch_binengine(source: str, resolver_path: str = DEFAULT_TELEMT_RESOLVER,
                   require_download_contract: bool = False) -> str:
    matches = list(LATEST_FUNCTION_RE.finditer(source))
    if len(matches) != 1:
        raise InstallerPatchError(
            f"expected exactly one Telemt latest-version function, found {len(matches)}"
        )
    patched = (
        source[:matches[0].start()]
        + _render_resolver_function(LATEST_FUNCTION_TEMPLATE, resolver_path)
        + source[matches[0].end():]
    )
    download_pattern = re.compile(
        r"^_binengine_fetch_into\(\) \{.*?^\}", re.MULTILINE | re.DOTALL
    )
    download_matches = list(download_pattern.finditer(patched))
    if require_download_contract and len(download_matches) != 1:
        raise InstallerPatchError(
            f"expected exactly one Telemt binary download function, found {len(download_matches)}"
        )
    if download_matches:
        if len(download_matches) != 1:
            raise InstallerPatchError("ambiguous Telemt binary download function")
        patched = (
            patched[:download_matches[0].start()]
            + _render_resolver_function(FETCH_FUNCTION_TEMPLATE, resolver_path)
            + patched[download_matches[0].end():]
        )
    return patched


def patch_bootstrap_installer(source: str, expected_sha256: str,
                              resolver_path: str = DEFAULT_TELEMT_RESOLVER) -> str:
    patched = patch_installer(source, expected_sha256)
    if patched.count(ENGINE_HOOK_ANCHOR) != 1:
        raise InstallerPatchError("expected exactly one upstream library-download hook")
    return patched.replace(ENGINE_HOOK_ANCHOR, ENGINE_HOOK, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bootstrap", action="store_true",
                      help="also patch the downloaded Telemt latest-version resolver")
    mode.add_argument("--patch-binengine", type=pathlib.Path,
                      help="patch an already-downloaded lib/binengine.sh in place")
    parser.add_argument("--source", type=pathlib.Path)
    parser.add_argument("--destination", type=pathlib.Path)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--resolver-path", default=DEFAULT_TELEMT_RESOLVER)
    args = parser.parse_args(argv)
    try:
        if args.patch_binengine is not None:
            original = args.patch_binengine.read_text(encoding="utf-8")
            args.patch_binengine.write_text(
                patch_binengine(original, args.resolver_path, require_download_contract=True),
                encoding="utf-8",
            )
            return 0
        if args.source is None or args.destination is None or args.expected_sha256 is None:
            parser.error("--source, --destination and --expected-sha256 are required")
        source = args.source.read_text(encoding="utf-8")
        patched = (
            patch_bootstrap_installer(source, args.expected_sha256, args.resolver_path)
            if args.bootstrap else patch_installer(source, args.expected_sha256)
        )
        args.destination.write_text(patched, encoding="utf-8")
    except (OSError, UnicodeError, InstallerPatchError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
