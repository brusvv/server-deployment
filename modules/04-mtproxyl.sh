#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

assert_public_ports_free() {
 local port output
 command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required to verify public port ownership before MTProxyL installer hand-off."
 for port in "${PUBLIC_HTTP_PORT:-80}" "${PUBLIC_HTTPS_PORT:-443}"; do
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "Invalid configured public TCP port: $port"
  (( port >= 1 && port <= 65535 )) || die "Configured public TCP port is out of range: $port"
  output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
   die "Could not inspect TCP port $port; refusing MTProxyL installer hand-off."
  if [[ -n "$output" ]]; then
   warn "SKIPPED: public TCP port $port is already occupied. MTProxyL needs a coordinated Selfmask/WEB cutover; the existing listener is left untouched and the profile may continue without MTProxyL."
   return 10
  fi
 done
}

run_layout_check() {
 python3 "$SD_ROOT/checks/mtproxyl-readiness.py" \
  --settings "${MTPROXYL_SETTINGS:-/opt/mtproxyl/settings.conf}" \
  --config "${HAPROXY_CONFIG:-/opt/mtproxyl/haproxy-custom.cfg}" \
  --web-domain "${WEB_DOMAIN:-}" \
  --selfmask-domain "${SELFMASK_DOMAIN:-}" \
  --selfmask-port "${SELFSTEAL_PORT:-8444}" \
  --remnawave-sni-domains "${REMNAWAVE_SNI_DOMAINS:-}" \
  --panel-domain "${PANEL_DOMAIN:-}" \
  --subscription-domain "${SUBSCRIPTION_DOMAIN:-}" \
  --selfsteal-domain "${SELFSTEAL_DOMAIN:-}"
}

# --check / --dry-run must never download or execute the third-party installer.
mtproxyl_bin="${MTPROXYL_BIN:-/usr/local/bin/mtproxyl}"
mtproxyl_version_file="${MTProxyL_DIR:-/opt/mtproxyl}/version"
if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 if [[ -x "$mtproxyl_bin" && -s "$mtproxyl_version_file" ]]; then
  installed_version="$(tr -d '[:space:]' < "$mtproxyl_version_file")"
  info "MTProxyL is installed; version=$installed_version."
  if ! run_layout_check; then
   warn "MTProxyL WEB + Selfmask layout is not ready; this was a read-only inspection."
  fi
 else
  warn "MTProxyL is not installed; run mode resolves the latest official release automatically."
 fi
 info "Read-only MTProxyL check complete; no installer was fetched or executed and no service was changed."
 exit 0
fi

if [[ -x "$mtproxyl_bin" && -s "$mtproxyl_version_file" ]]; then
 installed_version="$(tr -d '[:space:]' < "$mtproxyl_version_file")"
 warn "MTProxyL is already installed (version $installed_version); this installation stage will not overwrite it."
 warn "Use Manage → Network Services → MTProxyL / Telemt to update or roll back the existing installation."
 exit 10
fi

assert_public_ports_free || exit $?
work_dir="$(mktemp -d /tmp/mtproxyl-installer.XXXXXX)"
cleanup() { rm -rf -- "$work_dir"; }
trap cleanup EXIT

installer="$work_dir/install.sh"
source_kind="official-upstream"
source_commit=""
if [[ -n "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
 [[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
 [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] ||
  die "Local installer must be a regular, non-symlink file."
 cp -- "$MTPROXYL_INSTALLER_LOCAL" "$installer"
 source_kind="local-operator-supplied"
else
 have git || die "git is required to resolve the latest MTProxyL upstream commit."
 have curl || die "curl is required to download the latest MTProxyL installer."
 source_commit="$(git ls-remote https://github.com/Liafanx/MTProxyL.git refs/heads/main | awk 'NR==1 {print $1}')"
 [[ "$source_commit" =~ ^[0-9a-f]{40}$ ]] ||
  die "Could not resolve the latest MTProxyL upstream main commit."
 curl -fsSL --retry 3 --retry-delay 2 --retry-all-errors --max-time 60 \
  "https://raw.githubusercontent.com/Liafanx/MTProxyL/$source_commit/install.sh" -o "$installer" ||
  die "Could not download the latest MTProxyL installer at $source_commit."
fi

bash -n "$installer" || die "MTProxyL installer failed Bash syntax validation."
installer_shebang="$(head -n 1 "$installer")"
[[ "$installer_shebang" == "#!/bin/bash" || "$installer_shebang" == "#!/usr/bin/env bash" ]] ||
 die "MTProxyL installer has an unexpected file header."
if [[ "$source_kind" == "official-upstream" ]]; then
 grep -Fq 'REPO="Liafanx/MTProxyL"' "$installer" ||
  die "Downloaded installer does not identify the official Liafanx/MTProxyL repository."
 grep -Fq 'INSTALL_DIR="/opt/mtproxyl"' "$installer" ||
  die "Downloaded installer has an unexpected installation directory."
 # shellcheck disable=SC2016
 grep -Fq 'WANT_VERSION="${MTPROXYL_VERSION:-}"' "$installer" ||
  die "Downloaded installer no longer resolves the default latest release as expected."
fi
installer_sha256="$(sha256sum "$installer" | awk '{print $1}')"

printf '\n'
info "MTProxyL installer source: $source_kind."
if [[ -n "$source_commit" ]]; then
 info "Resolved latest MTProxyL upstream main commit: $source_commit."
fi
info "Installer SHA-256: $installer_sha256."
info "The official installer resolves the latest stable MTProxyL release, verifies its published archive checksum and falls back to a single upstream branch snapshot when needed."
warn "MTProxyL may activate its own HAProxy frontend during Selfmask/WEB setup. Public TCP/80 and TCP/443 were checked immediately before this stage; do not proceed until the Xray loopback cutover is ready."
confirm "Run the resolved MTProxyL installer and continue its interactive setup?" || exit 10
if [[ ! -t 0 ]] || ! ( : <> /dev/tty ) 2>/dev/null; then
 die "MTProxyL installation requires a controlling TTY; refusing to run an interactive upstream installer."
fi

info "MTProxyL installer output is sent directly to the terminal and is not written to the Server Deployment run log."
if [[ "$source_kind" == "official-upstream" ]]; then
 if env -u MTPROXYL_VERSION -u MTPROXYL_BRANCH bash "$installer" > /dev/tty 2>&1; then
  installer_status=0
 else
  installer_status=$?
 fi
else
 if bash "$installer" > /dev/tty 2>&1; then
  installer_status=0
 else
  installer_status=$?
 fi
fi
if (( installer_status == 0 )); then
 info "MTProxyL upstream installer returned successfully."
else
 err "MTProxyL installer failed with exit code $installer_status; review terminal output (not stored in the run log)."
 # Exit 10 is reserved by the parent installer for an intentional optional-stage skip.
 if (( installer_status == 10 )); then exit 11; fi
 exit "$installer_status"
fi

[[ -x "$mtproxyl_bin" && -s "$mtproxyl_version_file" ]] ||
 die "MTProxyL installer exited successfully but the expected CLI/version file is missing; inspect upstream installer logs before retrying."
installed_version="$(tr -d '[:space:]' < "$mtproxyl_version_file")"
[[ "$installed_version" =~ ^[0-9]+(\.[0-9]+){1,3}$ ]] ||
 die "MTProxyL installed version file contains an invalid version: $installed_version."
telemt_version=""
mtproxyl_engine_backend=""
if [[ -r "${MTProxyL_DIR:-/opt/mtproxyl}/settings.conf" ]]; then
 mtproxyl_engine_backend="$(sed -nE "s/^[[:space:]]*ENGINE_BACKEND=['\"]([^'\"]+)['\"][[:space:]]*$/\1/p" "${MTProxyL_DIR:-/opt/mtproxyl}/settings.conf" | tail -n 1)"
fi
case "$mtproxyl_engine_backend" in
 binary) telemt_version_file="${MTProxyL_DIR:-/opt/mtproxyl}/engine/.version" ;;
 docker) telemt_version_file="${MTProxyL_DIR:-/opt/mtproxyl}/.telemt_version" ;;
 *)
  if [[ -s "${MTProxyL_DIR:-/opt/mtproxyl}/engine/.version" ]]; then
   telemt_version_file="${MTProxyL_DIR:-/opt/mtproxyl}/engine/.version"
  else
   telemt_version_file="${MTProxyL_DIR:-/opt/mtproxyl}/.telemt_version"
  fi
  ;;
esac
if [[ -s "$telemt_version_file" ]]; then
 telemt_version="$(tr -d '[:space:]' < "$telemt_version_file")"
fi

state_file="${STATE_DIR:-/var/lib/server-deployment}/components/mtproxyl.json"
python3 - "$state_file" "$source_kind" "$source_commit" "$installer_sha256" "$installed_version" "$mtproxyl_engine_backend" "$telemt_version" <<'PY'
import datetime
import json
import os
from pathlib import Path
import tempfile
import sys

path = Path(sys.argv[1])
for component in (path, *path.parents):
    if component.is_symlink():
        raise SystemExit(f"Refusing to write MTProxyL state through symlink: {component}")
path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
os.chmod(path.parent, 0o700)
data = {
    "schema_version": 1,
    "component": "MTProxyL",
    "source_url": "https://github.com/Liafanx/MTProxyL",
    "source_kind": sys.argv[2],
    "source_commit": sys.argv[3] or None,
    "installer_sha256": sys.argv[4],
    "installed_version": sys.argv[5],
    "telemt_engine_backend": sys.argv[6] or None,
    "telemt_engine_version": sys.argv[7] or None,
    "stage_status": "installed",
    "recorded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
}
fd, temporary = tempfile.mkstemp(prefix=".mtproxyl.", dir=str(path.parent))
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)
    directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
except Exception:
    try:
        os.unlink(temporary)
    except OSError:
        pass
    raise
PY
info "MTProxyL $installed_version installed; Telemt engine backend=${mtproxyl_engine_backend:-unknown}, version=${telemt_version:-unknown}; provenance saved to $state_file."
info "Next: run the MTProxyL WEB + Selfmask readiness check before enabling the HAProxy adapter."
