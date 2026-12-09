#!/usr/bin/env bash
set -Eeuo pipefail

# Bootstrap mode: supports both a local checkout and:
#   bash <(curl -fsSL https://raw.githubusercontent.com/brusvv/server-deployment/main/install.sh)
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
SCRIPT_DIR=""
if [[ -n "$SCRIPT_SOURCE" ]]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "$SCRIPT_SOURCE")" 2>/dev/null && pwd -P)"
fi
REPO_URL="${SD_REPO_URL:-https://github.com/brusvv/server-deployment.git}"
REPO_REF="${SD_GIT_REF:-main}"
INSTALL_DIR="${SD_INSTALL_DIR:-/opt/server-deployment}"

configure_server_checkout() {
  local checkout="$1"
  [[ "${SD_KEEP_MARKDOWN:-0}" == "1" ]] && return 0
  # Deployment hosts need executable sources/configuration, not repository docs.
  git -C "$checkout" sparse-checkout init --no-cone
  git -C "$checkout" sparse-checkout set --no-cone "/*" "!*.md" "!/docs/"
  # Mark origin as a promisor remote so later fetches can omit Markdown blobs too.
  local origin_url
  origin_url="$(git -C "$checkout" remote get-url origin 2>/dev/null || true)"
  if [[ -n "$origin_url" && "${origin_url%.git}" == "${REPO_URL%.git}" ]]; then
    git -C "$checkout" config extensions.partialClone origin
    git -C "$checkout" config remote.origin.promisor true
    git -C "$checkout" config remote.origin.partialclonefilter blob:none
  fi
}


if [[ ! -f "$SCRIPT_DIR/lib/common.sh" ]]; then
  command -v git >/dev/null 2>&1 || {
    echo "ERROR: git is required for remote bootstrap." >&2
    exit 1
  }

  if [[ -e "$INSTALL_DIR" ]]; then
    if [[ -f "$INSTALL_DIR/lib/common.sh" && -d "$INSTALL_DIR/.git" ]]; then
      existing_ref="$(git -C "$INSTALL_DIR" branch --show-current)"
      if [[ "$existing_ref" != "$REPO_REF" ]]; then
        echo "ERROR: existing checkout is on '$existing_ref', but SD_GIT_REF requests '$REPO_REF'." >&2
        echo "Switch the checkout explicitly or use another SD_INSTALL_DIR." >&2
        exit 1
      fi
      if [[ -n "$(git -C "$INSTALL_DIR" status --porcelain --untracked-files=normal)" ]]; then
        echo "ERROR: existing checkout has local modifications or untracked files: $INSTALL_DIR" >&2
        echo "Commit/stash them or use another SD_INSTALL_DIR; bootstrap will not overwrite local work." >&2
        exit 1
      fi

      configure_server_checkout "$INSTALL_DIR"
      fetch_filter_args=()
      fetch_remote="$REPO_URL"
      origin_url="$(git -C "$INSTALL_DIR" remote get-url origin 2>/dev/null || true)"
      if [[ "${SD_KEEP_MARKDOWN:-0}" != "1" && -n "$origin_url" && "${origin_url%.git}" == "${REPO_URL%.git}" ]]; then
        fetch_filter_args=(--filter=blob:none)
        fetch_remote="origin"
      fi
      if [[ "$(git -C "$INSTALL_DIR" rev-parse --is-shallow-repository)" == "true" ]]; then
        git -C "$INSTALL_DIR" fetch "${fetch_filter_args[@]}" --quiet --unshallow "$fetch_remote" "refs/heads/$REPO_REF" || {
          echo "ERROR: could not refresh shallow checkout from $REPO_URL ($REPO_REF)." >&2
          exit 1
        }
      else
        git -C "$INSTALL_DIR" fetch "${fetch_filter_args[@]}" --quiet "$fetch_remote" "refs/heads/$REPO_REF" || {
          echo "ERROR: could not fetch $REPO_REF from $REPO_URL." >&2
          exit 1
        }
      fi

      if git -C "$INSTALL_DIR" merge-base --is-ancestor HEAD FETCH_HEAD; then
        git -C "$INSTALL_DIR" merge --ff-only FETCH_HEAD >/dev/null || {
          echo "ERROR: fast-forward update failed; checkout was not changed." >&2
          exit 1
        }
        echo "Updated existing checkout: $INSTALL_DIR ($REPO_REF)"
      elif git -C "$INSTALL_DIR" merge-base --is-ancestor FETCH_HEAD HEAD; then
        echo "Existing checkout is already ahead of remote $REPO_REF; keeping local commit."
      else
        echo "ERROR: local checkout and remote $REPO_REF have diverged." >&2
        echo "Resolve the branch explicitly or use another SD_INSTALL_DIR." >&2
        exit 1
      fi
    else
      echo "ERROR: $INSTALL_DIR exists but is not a server-deployment checkout." >&2
      echo "Set SD_INSTALL_DIR to another path or move the existing directory." >&2
      exit 1
    fi
  else
    mkdir -p "$(dirname -- "$INSTALL_DIR")"
    echo "Cloning server-deployment into $INSTALL_DIR ..."
    git clone --filter=blob:none --no-checkout --depth 1 --branch "$REPO_REF" "$REPO_URL" "$INSTALL_DIR"
    configure_server_checkout "$INSTALL_DIR"
    git -C "$INSTALL_DIR" checkout --quiet
  fi

  exec bash "$INSTALL_DIR/install.sh" "$@"
fi

# No-argument interactive launch opens the profile menu. Non-interactive and
# explicit CLI invocations retain the existing check/run behavior.
if (($# == 0)) && [[ -t 0 && -t 1 ]] && [[ -f "$SCRIPT_DIR/installer/main.sh" ]]; then
  exec bash "$SCRIPT_DIR/installer/main.sh"
fi

ROOT_DIR="$SCRIPT_DIR"
export SD_ROOT="$ROOT_DIR"
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
if [[ "${1:-}" == "backup" ]]; then
  shift
  export SD_MODE="${SD_MODE:-run}" SD_DRY_RUN="${SD_DRY_RUN:-0}"
  exec bash "$ROOT_DIR/modules/07-backup.sh" "$@"
fi
MODE=check STAGE=all DRY_RUN=0 CONFIGURE_BRIDGE=0
usage(){ echo "Usage: sudo ./install.sh [--check|--run] [--dry-run] [--configure-bridge] [--stage preflight|system|remnawave|api|adapter|mtproxyl|haproxy|validate|backup|warp-masque|routing-protection]"; echo "       sudo ./install.sh backup [create|list|restore /path/to/archive.tar.gz]"; }
persist_bridge_settings(){
 local file="$SD_ROOT/config/ports.env" tmp backup
 [[ -f "$file" && ! -L "$file" ]] || die "Expected a regular config file: $file"
 tmp="$(mktemp "${file}.tmp.XXXXXX")"
 awk -v enabled="$1" -v port="$2" '
  BEGIN { seen_enabled = 0; seen_port = 0 }
  /^SS_BRIDGE_ENABLED=/ { printf "SS_BRIDGE_ENABLED=\"%s\"\n", enabled; seen_enabled = 1; next }
  /^SS_BRIDGE_PORT=/ { printf "SS_BRIDGE_PORT=\"%s\"\n", port; seen_port = 1; next }
  { print }
  END {
   if (!seen_enabled) printf "SS_BRIDGE_ENABLED=\"%s\"\n", enabled
   if (!seen_port) printf "SS_BRIDGE_PORT=\"%s\"\n", port
  }
 ' "$file" > "$tmp"
 chmod --reference="$file" "$tmp"
 if cmp -s "$file" "$tmp"; then
  rm -f "$tmp"
  info "Shadowsocks bridge settings are unchanged."
  return 0
 fi
 backup="${file}.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
 cp -a "$file" "$backup"
 mv -f -- "$tmp" "$file"
 info "Bridge settings saved; local config backup: $backup"
}
configure_bridge(){
 [[ -t 0 ]] || die "Bridge configuration requires an interactive terminal."
 local current_enabled="${SS_BRIDGE_ENABLED:-0}"
 local current_port="${SS_BRIDGE_PORT:-9999}"
 local enabled answer port_value candidate port_number prompt="[y/N]"
 [[ "$current_enabled" == "1" ]] && prompt="[Y/n]"
 printf '\nShadowsocks bridge setup (VPS A → VPS B)\n'
 printf 'This saves the desired configuration only; it does not create or remove live bridge components.\n'
 read -r -p "Enable the bridge? $prompt " answer
 case "$answer" in
  "") enabled="$current_enabled" ;;
  y|Y|yes|YES) enabled=1 ;;
  n|N|no|NO) enabled=0 ;;
  *) die "Please answer yes or no." ;;
 esac
 port_value="$current_port"
 if [[ "$enabled" == "1" ]]; then
  while true; do
   read -r -p "Bridge port for TCP + UDP [$current_port]: " candidate
   candidate="${candidate:-$current_port}"
   if [[ "$candidate" =~ ^[0-9]{1,5}$ ]]; then
    port_number=$((10#$candidate))
    if (( port_number >= 1 && port_number <= 65535 && port_number != 2222 )); then
     port_value="$port_number"
     break
    fi
   fi
   warn "Enter a numeric port from 1 to 65535, except 2222 (node control port)."
  done
 fi
 if [[ "$DRY_RUN" == "1" ]]; then
  info "Dry-run: bridge settings were not written."
 else
  persist_bridge_settings "$enabled" "$port_value"
 fi
 if [[ "$current_enabled" == "1" && "$enabled" == "1" && "$current_port" != "$port_value" ]]; then
  warn "Port changed in local config only. Teardown the existing Geo Bridge before creating or attaching profiles with the new port; existing inbound/outbound/firewall state was not migrated."
 fi
 if [[ "$current_enabled" == "1" && "$enabled" == "0" ]]; then
  warn "Local config only: existing routes keep running until eGamesAPI Teardown. Teardown removes Entry routes/outbound, service user/squad and recorded UFW rules; then review the leftover SS inbound in B's Config Profile. This wizard does not change live services."
 fi
}
while (($#)); do
 case "$1" in
  --check) MODE=check;; --run) MODE=run;; --dry-run) DRY_RUN=1;; --configure-bridge) CONFIGURE_BRIDGE=1;;
  --stage) shift; (($#)) || die "--stage needs a value"; STAGE="$1";;
  -h|--help) usage; exit 0;; *) die "Unknown argument: $1";;
 esac; shift
done
export SD_MODE="$MODE" SD_DRY_RUN="$DRY_RUN"
# Export loaded port/service/domain values to child stage processes.
set -a
load_config
set +a
if [[ "$CONFIGURE_BRIDGE" == "1" ]]; then
 configure_bridge
 set -a
 load_config
 set +a
 if [[ "$DRY_RUN" == "1" ]]; then
  info "Dry-run complete. Bridge settings were not saved and no VPS service was changed."
 else
  info "Configuration saved. No VPS service, firewall or Remnawave profile was changed."
 fi
 exit 0
fi
init_logging
run_stage() {
 local name="$1" file="$2"
 info "===== $name ====="
 if [[ -n "$_log_file" ]]; then
  # Child stage stderr is piped through tee, so it is not a TTY. Enable the
  # same ANSI level colors for the live console, but strip them from the log.
  SD_FORCE_COLOR_LOGS=1 bash "$ROOT_DIR/modules/$file" 2>&1 \
   | tee >(sed -u 's/\x1B\[[0-9;]*m//g' >> "$_log_file")
 else
  bash "$ROOT_DIR/modules/$file"
 fi
}
run_optional_stage() {
 local name="$1" file="$2" result
 if run_stage "$name" "$file"; then
  return 0
 else
  result=$?
  if (( result == 10 )); then
   info "Optional stage $name skipped."
   return 0
  elif (( result == 11 )); then
   warn "Optional stage $name failed; continuing with the remaining stages."
   return 0
  fi
  return "$result"
 fi
}
run_check_stage() {
 local name="$1" file="$2" status
 if run_stage "$name" "$file"; then
  return 0
 else
  status=$?
  CHECK_FAILURES+=("$name:$status")
  warn "Read-only check for stage $name failed with exit code $status; continuing to inspect remaining stages."
  return 0
 fi
}

run_manual_stage() {
 local name="$1" file="$2" result
 if run_stage "$name" "$file"; then
  return 0
 else
  result=$?
  if (( result == 12 )); then
   warn "Stage $name requires manual completion and verification; continuing without claiming it was configured."
   return 0
  fi
  return "$result"
 fi
}
if [[ "$STAGE" == all ]]; then
 if [[ "$MODE" == run ]]; then
  # The direct full-run route is Extended+; pass its API contract to every child stage.
  export SD_INSTALL_PROFILE="remnawave-extended-plus"
  run_stage preflight 00-preflight.sh
  run_optional_stage backup 07-backup.sh
  run_stage system 01-system.sh; run_stage remnawave 02-remnawave.sh
  # The direct --run path is the complete Extended+ route. API authorization
  # and Routing & Protection are required; only proxy extras and WARP are optional.
  run_stage api 11-remnawave-api.sh
  run_manual_stage adapter 03-network-adapter.sh
  run_optional_stage mtproxyl 04-mtproxyl.sh
  run_optional_stage haproxy 05-haproxy.sh
  run_stage validate 06-validation.sh
  run_stage routing-protection 12-routing-protection.sh
  run_optional_stage warp-masque 08-warp-masque.sh
 else
  CHECK_FAILURES=()
  info "CHECK-ONLY: inspecting the complete installation path; no stage may mutate the VPS."
  run_check_stage preflight 00-preflight.sh
  run_check_stage backup 07-backup.sh
  run_check_stage system 01-system.sh
  run_check_stage remnawave 02-remnawave.sh
  run_check_stage api 11-remnawave-api.sh
  run_check_stage adapter 03-network-adapter.sh
  run_check_stage mtproxyl 04-mtproxyl.sh
  run_check_stage haproxy 05-haproxy.sh
  run_check_stage validate 06-validation.sh
  run_check_stage routing-protection 12-routing-protection.sh
  run_check_stage warp-masque 08-warp-masque.sh
  if (("${#CHECK_FAILURES[@]}" > 0)); then
   err "CHECK-ONLY completed with ${#CHECK_FAILURES[@]} failing stage check(s):"
   printf '  - %s\n' "${CHECK_FAILURES[@]}" >&2
   exit 1
  fi
  info "CHECK-ONLY complete; all installation stages were inspected without applying changes."
 fi
else
 case "$STAGE" in
  preflight) run_stage "$STAGE" 00-preflight.sh;; system) run_stage "$STAGE" 01-system.sh;;
  remnawave) run_stage "$STAGE" 02-remnawave.sh;; api) run_stage "$STAGE" 11-remnawave-api.sh;; adapter) run_stage "$STAGE" 03-network-adapter.sh;;
  mtproxyl) run_stage "$STAGE" 04-mtproxyl.sh;; haproxy) run_stage "$STAGE" 05-haproxy.sh;;
  validate) run_stage "$STAGE" 06-validation.sh;; backup) run_stage "$STAGE" 07-backup.sh;; warp-masque) run_stage "$STAGE" 08-warp-masque.sh;;
  routing-protection) run_stage "$STAGE" 12-routing-protection.sh;;
  *) die "Unknown stage: $STAGE";; esac
fi
