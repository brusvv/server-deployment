#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

usage() {
  printf '%s\n' \
    'Usage: sudo bash scripts/extended-runtime-evidence.sh --phase PHASE [--project-dir PATH] [--output-dir PATH]' \
    'PHASE: baseline | post-install | post-node | post-sni | post-reboot | post-repeat | post-fault | rollback' \
    'Read-only capture only. No installation, service lifecycle, firewall or Panel/Node mutation.'
}
PHASE=''
PROJECT_DIR='/opt/server-deployment'
OUTPUT_DIR=''
while (($#)); do
  case "$1" in
    --phase)
      shift
      (($# > 0)) || { usage >&2; exit 2; }
      PHASE="$1"
      ;;
    --project-dir)
      shift
      (($# > 0)) || { usage >&2; exit 2; }
      PROJECT_DIR="$1"
      ;;
    --output-dir)
      shift
      (($# > 0)) || { usage >&2; exit 2; }
      OUTPUT_DIR="$1"
      ;;
    -h|--help) usage; exit 0 ;;
    *) printf 'ERROR: unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
[[ "$PHASE" =~ ^[a-z0-9][a-z0-9-]{0,47}$ ]] || {
  printf 'ERROR: provide a short lowercase --phase label.\n' >&2
  usage >&2
  exit 2
}
[[ "$(id -u)" == 0 ]] || {
  echo 'ERROR: run as root so listener and firewall ownership can be recorded.' >&2
  exit 1
}
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
if [[ -z "$OUTPUT_DIR" ]]; then
  OUTPUT_DIR="/root/server-deployment-evidence/$STAMP-$PHASE"
fi
[[ "$OUTPUT_DIR" == /* ]] || { echo 'ERROR: --output-dir must be absolute.' >&2; exit 2; }
[[ ! -e "$OUTPUT_DIR" && ! -L "$OUTPUT_DIR" ]] || {
  printf 'ERROR: refusing to overwrite %s\n' "$OUTPUT_DIR" >&2
  exit 1
}
install -d -m 0700 -- "$OUTPUT_DIR"
chmod 0700 -- "$OUTPUT_DIR"

capture() {
  local name="$1" rc=0
  shift
  if "$@" >"$OUTPUT_DIR/$name.txt" 2>&1; then rc=0; else rc=$?; fi
  printf '%s\n' "$rc" >"$OUTPUT_DIR/$name.exit"
  chmod 0600 "$OUTPUT_DIR/$name.txt" "$OUTPUT_DIR/$name.exit"
  return 0
}

{
  printf 'phase=%s\ncaptured_at_utc=%s\nproject_dir=%s\noutput_dir=%s\nmode=read-only-capture\n' \
    "$PHASE" "$STAMP" "$PROJECT_DIR" "$OUTPUT_DIR"
} >"$OUTPUT_DIR/metadata.txt"
chmod 0600 "$OUTPUT_DIR/metadata.txt"

capture os_release cat /etc/os-release
capture kernel uname -a
capture architecture dpkg --print-architecture
capture virtualization systemd-detect-virt
capture cpu_memory bash -c 'nproc; free -h; df -hT'
capture network_addresses ip -brief address
capture network_routes ip route show table all
capture network_dns getent ahosts github.com
capture listeners_tcp_udp ss -H -lntup
capture listeners_unix ss -H -lxnp
capture package_versions dpkg-query -W docker.io docker-ce docker-compose-plugin haproxy ufw iproute2 nftables xray-core
capture project_commit git -C "$PROJECT_DIR" rev-parse HEAD
capture project_branch git -C "$PROJECT_DIR" branch --show-current
capture project_status git -C "$PROJECT_DIR" status --short --branch
capture systemd_units bash -c 'systemctl list-units --all --type=service --no-legend --no-pager | grep -Ei "remnawave|remnanode|xray|mtproxyl|telemt|haproxy|nginx|docker|ufw"'
capture systemd_unit_files bash -c 'systemctl list-unit-files --type=service --no-legend --no-pager | grep -Ei "remnawave|remnanode|xray|mtproxyl|telemt|haproxy|nginx|docker|ufw"'
capture systemd_key_properties systemctl show --no-pager -p Id -p LoadState -p ActiveState -p SubState -p MainPID docker.service mtproxyl-haproxy.service ufw.service
capture docker_containers bash -c 'docker ps --no-trunc --format "{{.Names}}\t{{.Image}}\t{{.ID}}\t{{.Status}}\t{{.Ports}}"'
capture docker_images bash -c 'docker image ls --digests --no-trunc'
capture docker_compose_projects bash -c 'docker compose ls --format json'
capture docker_container_runtime bash -c 'docker inspect --format "{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.HostConfig.NetworkMode}}|{{json .Mounts}}" remnawave remnawave-db remnawave-redis remnawave-nginx remnawave-subscription-page remnanode'
capture dependency_lock_files bash -c 'if [[ -d /var/lib/server-deployment/dependency-locks ]]; then find /var/lib/server-deployment/dependency-locks -maxdepth 3 -type f -printf "%m %u:%g %s %p\n" | sort; else echo "dependency lock directory absent"; exit 127; fi'
capture profile_acceptance bash "$PROJECT_DIR/checks/profile-acceptance.sh"
capture ufw_status ufw status verbose
capture nft_ruleset nft list ruleset
capture xray_version bash -c 'docker exec remnanode xray version'
capture haproxy_version bash -c 'if [[ -x /opt/mtproxyl-haproxy/sbin/haproxy ]]; then /opt/mtproxyl-haproxy/sbin/haproxy -vv; else echo "HAProxy binary not found"; exit 127; fi'
capture haproxy_config_check bash -c 'if [[ -x /opt/mtproxyl-haproxy/sbin/haproxy && -s /opt/mtproxyl/haproxy-custom.cfg ]]; then /opt/mtproxyl-haproxy/sbin/haproxy -c -f /opt/mtproxyl/haproxy-custom.cfg; else echo "HAProxy binary or active config not found"; exit 127; fi'

{
  for file in \
    "$PROJECT_DIR/install.sh" \
    "$PROJECT_DIR/profiles/remnawave-extended/profile.sh" \
    "$PROJECT_DIR/modules/03-network-adapter.sh" \
    "$PROJECT_DIR/modules/15-proxy-stack.sh" \
    "$PROJECT_DIR/lib/haproxy_bootstrap_manager.py" \
    "$PROJECT_DIR/lib/egamesapi-install-state.sh" \
    "$PROJECT_DIR/scripts/mtproxyl-bootstrap-wrapper.sh" \
    "$PROJECT_DIR/config/domains.env" \
    "$PROJECT_DIR/config/ports.env" \
    "$PROJECT_DIR/config/services.env" \
    /opt/remnawave/docker-compose.yml \
    /opt/remnanode/docker-compose.yml \
    /opt/mtproxyl/settings.conf \
    /opt/mtproxyl/haproxy-custom.cfg \
    /opt/mtproxyl-haproxy/sbin/haproxy \
    /etc/systemd/system/mtproxyl-haproxy.service; do
    if [[ -L "$file" ]]; then
      printf 'SYMLINK_NOT_FOLLOWED  %s\n' "$file"
    elif [[ -f "$file" ]]; then
      stat -c 'FILE  %n  mode=%a  owner=%U:%G  size=%s  mtime=%y' "$file"
      sha256sum -- "$file"
    else
      printf 'MISSING  %s\n' "$file"
    fi
  done
} >"$OUTPUT_DIR/file_metadata_and_sha256.txt"
chmod 0600 "$OUTPUT_DIR/file_metadata_and_sha256.txt"

cat >"$OUTPUT_DIR/README.txt" <<EOF
Evidence bundle: $STAMP-$PHASE
Capture mode: READ-ONLY. No deployment state was intentionally changed.
Each *.exit file records the exit code for its corresponding command output.
A non-zero command exit means tooling/state was unavailable; it is not automatically a product FAIL.
This bundle may contain hostnames, IP addresses, listener owners, mount paths and firewall policy.
Keep it private and redact it before sharing.
Secret file contents, Docker environment variables, API tokens, passwords, UUIDs,
private keys and full Compose .env values are intentionally not collected.
EOF
chmod 0600 "$OUTPUT_DIR/README.txt"
SUMS_TMP="$(mktemp /tmp/server-deployment-runtime-sums.XXXXXX)"
chmod 0600 "$SUMS_TMP"
(
  cd "$OUTPUT_DIR"
  find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > "$SUMS_TMP"
)
install -m 0600 "$SUMS_TMP" "$OUTPUT_DIR/SHA256SUMS"
rm -f -- "$SUMS_TMP"
printf 'Evidence captured in: %s\nRead-only capture complete; review and redact before sharing.\n' "$OUTPUT_DIR"
