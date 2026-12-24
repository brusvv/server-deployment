#!/usr/bin/env bash
# Safe DigitalOcean provisioning for a disposable Ubuntu Server 24.04 runtime VM.
# Default: plan only. --execute requires a typed confirmation.
set -Eeuo pipefail
umask 077

DOCTL_BIN="${DOCTL_BIN:-doctl}"
DO_REGION="${DO_REGION:-fra1}"
DO_SIZE="${DO_SIZE:-s-4vcpu-8gb}"
DO_IMAGE="${DO_IMAGE:-ubuntu-24-04-x64}"
SSH_PUBLIC_KEY_FILE="${SSH_PUBLIC_KEY_FILE:-}"
SSH_PRIVATE_KEY_FILE="${SSH_PRIVATE_KEY_FILE:-}"
OPERATOR_CIDR="${OPERATOR_CIDR:-}"
STATE_ROOT="${XDG_STATE_HOME:-$HOME/.local/state}/server-deployment-runtime-acceptance"
DROPLET_NAME="sd-runtime-acceptance-$(date -u +%Y%m%d%H%M%S)"
MODE=plan
DROPLET_ID=""
POWERED_OFF=0
WORK_DIR=""
RUN_DIR=""

usage() {
  cat <<'EOF'
Usage: bash scripts/provision-runtime-acceptance-do.sh [--plan|--execute] [options]

Options:
  --plan                    Plan only (default).
  --execute                 Create the SSH-only Droplet and baseline snapshot.
  --name NAME               Droplet name.
  --region SLUG             Default: fra1.
  --size SLUG               s-4vcpu-8gb (recommended) or s-2vcpu-4gb (minimum).
  --image SLUG              Only ubuntu-24-04-x64 is accepted.
  --ssh-public-key PATH     Dedicated test public key.
  --ssh-private-key PATH    Matching private key (used only for SSH checks).
  --operator-cidr CIDR      One operator IPv4 /32 allowed to TCP/22.
  -h, --help                Show this help.

Environment equivalents: DOCTL_BIN, DO_REGION, DO_SIZE, DO_IMAGE,
SSH_PUBLIC_KEY_FILE, SSH_PRIVATE_KEY_FILE, OPERATOR_CIDR.

doctl must already be authenticated outside this repository. No token is stored
or printed by this script. No ingress is opened for TCP/80, 443, 24443 or 24444.
EOF
}
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '[runtime-vm] %s\n' "$*"; }

cleanup() {
  local rc=$?
  if [[ "$POWERED_OFF" == 1 && -n "$DROPLET_ID" ]]; then
    "$DOCTL_BIN" compute droplet-action power-on "$DROPLET_ID" --wait --wait-timeout 10m >/dev/null 2>&1 || \
      printf 'WARNING: power-on failed; start Droplet %s in the provider console.\n' "$DROPLET_ID" >&2
  fi
  [[ -z "$WORK_DIR" ]] || rm -rf -- "$WORK_DIR"
  exit "$rc"
}

while (($#)); do
  case "$1" in
    --plan) MODE=plan ;;
    --execute) MODE=execute ;;
    --name) shift; (($#)) || die "--name needs a value"; DROPLET_NAME="$1" ;;
    --region) shift; (($#)) || die "--region needs a value"; DO_REGION="$1" ;;
    --size) shift; (($#)) || die "--size needs a value"; DO_SIZE="$1" ;;
    --image) shift; (($#)) || die "--image needs a value"; DO_IMAGE="$1" ;;
    --ssh-public-key) shift; (($#)) || die "--ssh-public-key needs a path"; SSH_PUBLIC_KEY_FILE="$1" ;;
    --ssh-private-key) shift; (($#)) || die "--ssh-private-key needs a path"; SSH_PRIVATE_KEY_FILE="$1" ;;
    --operator-cidr) shift; (($#)) || die "--operator-cidr needs a value"; OPERATOR_CIDR="$1" ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
  shift
done

[[ "$DROPLET_NAME" =~ ^[a-z0-9][a-z0-9-]{2,62}$ ]] || die "Invalid Droplet name."
case "$DO_SIZE" in s-2vcpu-4gb|s-4vcpu-8gb) ;; *) die "Allowed sizes: s-2vcpu-4gb or s-4vcpu-8gb." ;; esac
[[ "$DO_IMAGE" == ubuntu-24-04-x64 ]] || die "Only the official Ubuntu 24.04 amd64 image is allowed."

if [[ "$MODE" == plan ]]; then
  printf 'PLAN ONLY — no provider resources will be created.\nDroplet=%s\nImage=%s\nRegion=%s\nSize=%s\n' \
    "$DROPLET_NAME" "$DO_IMAGE" "$DO_REGION" "$DO_SIZE"
  printf 'Inbound: TCP/22 from OPERATOR_CIDR only. Public 80/443/24443/24444 stay closed.\n'
  printf 'Snapshot: graceful shutdown -> snapshot -> power-on. Dependencies are not installed.\n'
  printf 'To create, supply the dedicated test SSH keypair and operator /32, verify provider console, then use --execute.\n'
  exit 0
fi

command -v "$DOCTL_BIN" >/dev/null 2>&1 || die "Install the official doctl CLI and authenticate outside the repository."
command -v jq >/dev/null 2>&1 || die "jq is required."
command -v ssh >/dev/null 2>&1 || die "ssh is required."
command -v ssh-keygen >/dev/null 2>&1 || die "ssh-keygen is required."
command -v python3 >/dev/null 2>&1 || die "python3 is required."
command -v git >/dev/null 2>&1 || die "git is required to record the exact checkout."
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
CHECKOUT_SHA="$(git -C "$REPO_ROOT" rev-parse HEAD)"
[[ -z "$(git -C "$REPO_ROOT" status --porcelain)" ]] || die "Provisioning checkout has modified or untracked files; commit/stash them before provisioning."
[[ -f "$SSH_PUBLIC_KEY_FILE" && ! -L "$SSH_PUBLIC_KEY_FILE" ]] || die "Set SSH_PUBLIC_KEY_FILE to a regular public key file."
[[ -f "$SSH_PRIVATE_KEY_FILE" && ! -L "$SSH_PRIVATE_KEY_FILE" ]] || die "Set SSH_PRIVATE_KEY_FILE to the matching regular private key."
[[ -n "$OPERATOR_CIDR" ]] || die "Set OPERATOR_CIDR to a single IPv4 /32."
python3 - "$OPERATOR_CIDR" <<'PY'
import ipaddress, sys
network = ipaddress.ip_network(sys.argv[1], strict=False)
if network.version != 4 or network.prefixlen != 32:
    raise SystemExit("OPERATOR_CIDR must be one IPv4 address with /32.")
PY
python3 - "$(stat -c '%a' "$SSH_PRIVATE_KEY_FILE")" <<'PY'
import sys
if int(sys.argv[1], 8) & 0o077:
    raise SystemExit("Private key permissions must be 0600 or stricter.")
PY
pub_line="$(awk 'NF { print; count++ } END { if (count != 1) exit 1 }' "$SSH_PUBLIC_KEY_FILE")" || die "Public key file must contain one non-empty line."
[[ "$pub_line" == ssh-ed25519\ * ]] || die "Use a dedicated ed25519 test key."
ssh-keygen -lf "$SSH_PUBLIC_KEY_FILE" >/dev/null 2>&1 || die "Invalid SSH public key."

# Verify the private key matches the public key before importing anything or
# creating billable resources. An encrypted private key may be unlocked in
# ssh-agent; otherwise this check supports an unencrypted private key.
public_key_id="$(awk '{ print $1 " " $2 }' "$SSH_PUBLIC_KEY_FILE")"
private_key_id=""
if command -v ssh-add >/dev/null 2>&1; then
  private_key_id="$(ssh-add -L 2>/dev/null | awk -v wanted="$public_key_id" '$1 " " $2 == wanted { print $1 " " $2; exit }')"
fi
if [[ -z "$private_key_id" ]]; then
  private_key_id="$(ssh-keygen -y -P '' -f "$SSH_PRIVATE_KEY_FILE" 2>/dev/null | awk 'NF { print $1 " " $2; exit }' || true)"
fi
[[ -n "$private_key_id" && "$private_key_id" == "$public_key_id" ]] || die "SSH private/public key mismatch. Unlock the matching private key in ssh-agent or provide the correct keypair."

# Provider-side fail-closed checks happen before the first account mutation.
account_status="$("$DOCTL_BIN" account get --format Status --no-header | tr -d '\r' | tail -n 1 | xargs)"
droplet_limit="$("$DOCTL_BIN" account get --format DropletLimit --no-header | tr -d '\r' | tail -n 1 | xargs)"
[[ "$account_status" == active ]] || die "DigitalOcean account status is '$account_status', not active. Resolve the provider warning/hold first."
[[ "$droplet_limit" =~ ^[0-9]+$ ]] || die "Could not read the Droplet quota."
droplet_count="$("$DOCTL_BIN" compute droplet list --format ID --no-header | awk 'NF { n++ } END { print n+0 }')"
(( droplet_count < droplet_limit )) || die "Droplet quota reached ($droplet_count/$droplet_limit)."
"$DOCTL_BIN" compute region list --format Slug --no-header | grep -Fxq "$DO_REGION" || die "Region not available: $DO_REGION."
"$DOCTL_BIN" compute size list --format Slug --no-header | grep -Fxq "$DO_SIZE" || die "Size not available: $DO_SIZE."
"$DOCTL_BIN" compute image list-distribution --public --format Slug --no-header | grep -Fxq "$DO_IMAGE" || die "Ubuntu image not available: $DO_IMAGE."

install -d -m 0700 -- "$STATE_ROOT"
RUN_DIR="$STATE_ROOT/$DROPLET_NAME"
[[ ! -e "$RUN_DIR" && ! -L "$RUN_DIR" ]] || die "State directory already exists: $RUN_DIR."
install -d -m 0700 -- "$RUN_DIR"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/sd-runtime-vm.XXXXXX")"
chmod 0700 "$WORK_DIR"
trap cleanup EXIT

TAG="${DROPLET_NAME}-ssh-only"
FIREWALL_NAME="${DROPLET_NAME}-ssh-only"
SNAPSHOT_NAME="${DROPLET_NAME}-baseline"
KEY_NAME="${DROPLET_NAME}-key"
USER_DATA="$WORK_DIR/cloud-init.yaml"
KNOWN_HOSTS="$RUN_DIR/known_hosts"

cat >"$USER_DATA" <<EOF
#cloud-config
users:
  - default
  - name: acceptance
    groups: [sudo]
    shell: /bin/bash
    sudo: ["ALL=(ALL) NOPASSWD:ALL"]
    lock_passwd: true
    ssh_authorized_keys:
      - $pub_line
ssh_pwauth: false
disable_root: true
write_files:
  - path: /etc/ssh/sshd_config.d/60-runtime-acceptance.conf
    owner: root:root
    permissions: '0600'
    content: |
      PasswordAuthentication no
      KbdInteractiveAuthentication no
      PermitRootLogin no
      AllowUsers acceptance
runcmd:
  - [ bash, -lc, "sshd -t && systemctl reload ssh" ]
EOF
chmod 0600 "$USER_DATA"

read -r -p "Confirm the provider console opens and snapshot restore access is available (type CONSOLE_VERIFIED): " console_confirmation
[[ "$console_confirmation" == "CONSOLE_VERIFIED" ]] || die "Provider console/recovery access was not confirmed."
read -r -p "Type CREATE $DROPLET_NAME to create billable resources: " confirmation
[[ "$confirmation" == "CREATE $DROPLET_NAME" ]] || die "Creation was not confirmed."

key_fingerprint="$("$DOCTL_BIN" compute ssh-key import "$KEY_NAME" --public-key-file "$SSH_PUBLIC_KEY_FILE" --format FingerPrint --no-header | tail -n 1 | xargs)"
[[ -n "$key_fingerprint" ]] || die "Could not import/resolve the SSH key."
"$DOCTL_BIN" compute tag create "$TAG" >/dev/null

firewall_json="$("$DOCTL_BIN" compute firewall create \
  --name "$FIREWALL_NAME" \
  --tag-names "$TAG" \
  --inbound-rules "protocol:tcp,ports:22,address:$OPERATOR_CIDR" \
  --outbound-rules "protocol:tcp,ports:all,address:0.0.0.0/0 protocol:udp,ports:all,address:0.0.0.0/0 protocol:icmp,address:0.0.0.0/0" \
  --output json)"
FIREWALL_ID="$(printf '%s' "$firewall_json" | jq -r '(.firewall // (if type=="array" then .[0] else . end) // .) | .id // empty')"
[[ -n "$FIREWALL_ID" ]] || die "Firewall was created but ID parsing failed; inspect provider console."

droplet_json="$("$DOCTL_BIN" compute droplet create "$DROPLET_NAME" \
  --size "$DO_SIZE" --image "$DO_IMAGE" --region "$DO_REGION" \
  --ssh-keys "$key_fingerprint" --user-data-file "$USER_DATA" \
  --tag-names "$TAG" --enable-monitoring --wait --wait-timeout 15m --output json)"
DROPLET_ID="$(printf '%s' "$droplet_json" | jq -r 'if type=="array" then (.[0].droplet.id // .[0].id) else (.droplet.id // .id) end // empty')"
DROPLET_IP="$(printf '%s' "$droplet_json" | jq -r 'if type=="array" then (.[0].droplet.networks.v4[]? | select(.type=="public") | .ip_address) else (.droplet.networks.v4[]? | select(.type=="public") | .ip_address) end' | head -n 1)"
DROPLET_IMAGE_ID="$(printf '%s' "$droplet_json" | jq -r 'if type=="array" then (.[0].droplet.image.id // empty) else (.droplet.image.id // empty) end')"
if [[ -z "$DROPLET_IP" || "$DROPLET_IP" == null ]]; then
  droplet_get="$("$DOCTL_BIN" compute droplet get "$DROPLET_ID" --output json)"
  DROPLET_IP="$(printf '%s' "$droplet_get" | jq -r '(.droplet // .) | .networks.v4[]? | select(.type=="public") | .ip_address' | head -n 1)"
  [[ -n "$DROPLET_IMAGE_ID" ]] || DROPLET_IMAGE_ID="$(printf '%s' "$droplet_get" | jq -r '(.droplet // .) | .image.id // empty')"
fi
[[ "$DROPLET_ID" =~ ^[0-9]+$ ]] || die "Droplet was created but its ID could not be parsed; inspect provider console."
[[ "$DROPLET_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "Droplet IPv4 not found; inspect provider console."
[[ "$DROPLET_IMAGE_ID" =~ ^[0-9]+$ ]] || die "Provider image ID could not be read; inspect provider console."

cat >"$RUN_DIR/metadata.txt" <<EOF
droplet_name=$DROPLET_NAME
droplet_id=$DROPLET_ID
public_ipv4=$DROPLET_IP
firewall_id=$FIREWALL_ID
ssh_key_fingerprint=$key_fingerprint
tag=$TAG
image=$DO_IMAGE
region=$DO_REGION
size=$DO_SIZE
operator_cidr=$OPERATOR_CIDR
droplet_image_id=$DROPLET_IMAGE_ID
server_deployment_checkout_sha=$CHECKOUT_SHA
created_at_utc=$(date -u +%FT%TZ)
EOF
chmod 0600 "$RUN_DIR/metadata.txt"

SSH_OPTS=(-i "$SSH_PRIVATE_KEY_FILE" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$KNOWN_HOSTS" -o IdentitiesOnly=yes)
ssh_ready=0
log "Waiting for SSH on acceptance@$DROPLET_IP (TCP/22 from $OPERATOR_CIDR only)."
for _ in $(seq 1 60); do
  if ssh "${SSH_OPTS[@]}" "acceptance@$DROPLET_IP" true >/dev/null 2>&1; then ssh_ready=1; break; fi
  sleep 10
done
(( ssh_ready == 1 )) || die "SSH did not become ready; use provider console and do not open additional ports."

ssh "${SSH_OPTS[@]}" "acceptance@$DROPLET_IP" 'set -eu
  . /etc/os-release
  test "$VERSION_ID" = "24.04"
  test "$(dpkg --print-architecture)" = amd64
  test "$(nproc)" -ge 2
  awk '\''/^MemTotal:/ { if ($2 < 3900000) exit 1 }'\'' /proc/meminfo
  test "$(df -Pk / | awk '\''NR==2 {print $2}'\'')" -ge 39000000
  cat /etc/os-release
  printf "architecture="; dpkg --print-architecture
  printf "vcpus="; nproc
  free -h
  df -hT /
  ip -brief address
  ip route
  ss -H -lntup
' >"$RUN_DIR/baseline.txt"
chmod 0600 "$RUN_DIR/baseline.txt"

log "Gracefully shutting down for a consistent pre-install snapshot."
ssh "${SSH_OPTS[@]}" "acceptance@$DROPLET_IP" 'sudo shutdown -h now' >/dev/null 2>&1 || true
for _ in $(seq 1 60); do
  status="$("$DOCTL_BIN" compute droplet get "$DROPLET_ID" --output json | jq -r '(.droplet // .) | .status // empty')"
  [[ "$status" == off ]] && { POWERED_OFF=1; break; }
  sleep 5
done
[[ "$POWERED_OFF" == 1 ]] || die "Graceful shutdown not confirmed; refusing a forced power-off snapshot."
"$DOCTL_BIN" compute droplet-action snapshot "$DROPLET_ID" --snapshot-name "$SNAPSHOT_NAME" --wait --wait-timeout 30m >/dev/null
snapshot_listing="$("$DOCTL_BIN" compute droplet snapshots "$DROPLET_ID" --format ID,Name --no-header)"
snapshot_id="$(printf '%s\n' "$snapshot_listing" | awk -v name="$SNAPSHOT_NAME" '$2 == name { print $1; exit }')"
[[ -n "$snapshot_id" ]] || die "Snapshot completed but ID lookup failed; inspect provider snapshots."

"$DOCTL_BIN" compute droplet-action power-on "$DROPLET_ID" --wait --wait-timeout 10m >/dev/null
POWERED_OFF=0
ssh_ready=0
for _ in $(seq 1 60); do
  if ssh "${SSH_OPTS[@]}" "acceptance@$DROPLET_IP" true >/dev/null 2>&1; then ssh_ready=1; break; fi
  sleep 10
done
(( ssh_ready == 1 )) || die "Droplet powered on but SSH has not returned; use provider console and keep the snapshot."

printf 'snapshot_name=%s\nsnapshot_id=%s\nbaseline_created_at_utc=%s\n' \
  "$SNAPSHOT_NAME" "$snapshot_id" "$(date -u +%FT%TZ)" >>"$RUN_DIR/metadata.txt"
chmod 0600 "$RUN_DIR/metadata.txt"
cat >"$RUN_DIR/README.txt" <<EOF
No provider API token, private SSH key or application credential is stored here.
Directory permissions: 0700; files: 0600.
Droplet ID: $DROPLET_ID
Public IPv4: $DROPLET_IP
Firewall ID: $FIREWALL_ID
Snapshot ID: $snapshot_id
No application dependencies have been installed.
No inbound port has been opened except TCP/22 from $OPERATOR_CIDR.
EOF
chmod 0600 "$RUN_DIR/README.txt"

log "Provisioning complete. Local metadata: $RUN_DIR"
log "Baseline snapshot: $snapshot_id"
log "No application dependencies or public proxy ingress were installed or opened."
log "After acceptance destroy with: $DOCTL_BIN compute droplet delete $DROPLET_ID"
log "Then remove firewall $FIREWALL_ID and tag $TAG if no longer used."
