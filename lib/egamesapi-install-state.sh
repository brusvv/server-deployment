#!/usr/bin/env bash
# Read-only fail-closed guard for the pinned eGamesAPI installation hand-off.
# Exit 20 means RECOVERY_REQUIRED; no cleanup, compose, volume or Panel action
# is ever attempted from this helper.
_egamesapi_state_error() {
  printf 'ERROR: %s\n' "$*" >&2
}

egamesapi_install_state_check_paths() {
  local -a component_dirs=()
  local -a evidence=()
  local path container volume containers volumes

  if (($#)); then
    component_dirs=("$@")
  else
    component_dirs=(
      /opt/remnawave
      /opt/remnanode
      /opt/subscription
    )
  fi

  for path in "${component_dirs[@]}"; do
    if [[ -e "$path" || -L "$path" ]]; then
      evidence+=("path:$path")
    fi
  done

  if command -v docker >/dev/null 2>&1; then
    if ! docker info >/dev/null 2>&1; then
      _egamesapi_state_error "RECOVERY_REQUIRED: Docker is installed but its daemon cannot be queried. Existing/partial eGamesAPI state cannot be ruled out; no installer was started."
      return 20
    fi

    if ! containers="$(docker ps -a --format '{{.Names}}' 2>/dev/null)"; then
      _egamesapi_state_error "RECOVERY_REQUIRED: Docker container inventory failed. Existing/partial eGamesAPI state cannot be ruled out; no installer was started."
      return 20
    fi

    while IFS= read -r container; do
      case "$container" in
        remnawave|remnawave-db|remnawave-db-*|remnawave-redis|remnawave-redis-*|remnawave-nginx|remnawave-nginx-*|remnawave-subscription-page|remnawave-subscription-page-*|remnanode|remnanode-*)
          evidence+=("container:$container")
          ;;
      esac
    done <<< "$containers"

    if ! volumes="$(docker volume ls --format '{{.Name}}' 2>/dev/null)"; then
      _egamesapi_state_error "RECOVERY_REQUIRED: Docker volume inventory failed. Existing/partial eGamesAPI state cannot be ruled out; no installer was started."
      return 20
    fi

    while IFS= read -r volume; do
      case "$volume" in
        remnawave_*|remnawave-*|remnanode_*|remnanode-*|subscription_*|subscription-*)
          evidence+=("volume:$volume")
          ;;
      esac
    done <<< "$volumes"
  else
    # Docker may be unavailable while its persistent volume data still exists.
    # Inspect only well-known eGamesAPI volume-name prefixes; do not traverse or
    # modify Docker's data root.
    for path in \
      /var/lib/docker/volumes/remnawave_* \
      /var/lib/docker/volumes/remnawave-* \
      /var/lib/docker/volumes/remnanode_* \
      /var/lib/docker/volumes/remnanode-* \
      /var/lib/docker/volumes/subscription_* \
      /var/lib/docker/volumes/subscription-*; do
      if [[ -e "$path" || -L "$path" ]]; then
        evidence+=("docker-volume-path:$path")
      fi
    done
  fi

  if ((${#evidence[@]} > 0)); then
    _egamesapi_state_error "RECOVERY_REQUIRED: existing or partial eGamesAPI deployment evidence was found:"
    for path in "${evidence[@]}"; do
      printf '  - %s\n' "$path" >&2
    done
    _egamesapi_state_error "Automatic resume is not implemented. Do not retry the full profile and do not choose eGamesAPI Reinstall. Take an external snapshot/backup and reconcile the existing containers, Compose directories, volumes and Panel objects before a separately approved recovery."
    return 20
  fi

  return 0
}

# Production entry point always uses the canonical eGamesAPI component roots.
# The separate *_paths function is the explicit fixture seam used by tests.
egamesapi_install_state_check() {
  egamesapi_install_state_check_paths /opt/remnawave /opt/remnanode /opt/subscription
}
