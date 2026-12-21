#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
TEMP="$(mktemp -d)"
trap 'rm -rf -- "$TEMP"' EXIT
mkdir -p "$TEMP/bin" "$TEMP/empty-state"

cat >"$TEMP/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -Eeuo pipefail
case "${1:-}" in
  info)
    [[ "${FAKE_DOCKER_INFO_STATUS:-0}" == "0" ]]
    ;;
  ps)
    [[ "${2:-}" == "-a" ]] || exit 2
    printf '%s\n' "${FAKE_DOCKER_CONTAINERS:-}"
    ;;
  volume)
    [[ "${2:-}" == "ls" ]] || exit 2
    printf '%s\n' "${FAKE_DOCKER_VOLUMES:-}"
    [[ "${FAKE_DOCKER_VOLUME_STATUS:-0}" == "0" ]] || exit 1
    ;;
  *)
    exit 2
    ;;
esac
STUB
chmod 0755 "$TEMP/bin/docker"
PATH="$TEMP/bin:$PATH"
export PATH
source "$ROOT/lib/egamesapi-install-state.sh"

# Clean machine: successful read-only Docker inventory and no component paths.
egamesapi_install_state_check_paths "$TEMP/empty-state/panel" "$TEMP/empty-state/node" "$TEMP/empty-state/subscription"

# A partial filesystem tree blocks the installer and leaves its sentinel intact.
mkdir -p "$TEMP/partial-panel"
printf 'preserve-me\n' >"$TEMP/partial-panel/.env"
set +e
egamesapi_install_state_check_paths "$TEMP/partial-panel" "$TEMP/empty-state/node" "$TEMP/empty-state/subscription" >"$TEMP/path.out" 2>&1
status=$?
set -e
[[ "$status" -eq 20 ]]
grep -Fq "path:$TEMP/partial-panel" "$TEMP/path.out"
[[ "$(cat "$TEMP/partial-panel/.env")" == "preserve-me" ]]

# A symlinked component directory is evidence too; the target is never opened
# or modified by the guard.
mkdir -p "$TEMP/real-state"
ln -s "$TEMP/real-state" "$TEMP/partial-link"
set +e
egamesapi_install_state_check_paths "$TEMP/partial-link" "$TEMP/empty-state/node" "$TEMP/empty-state/subscription" >"$TEMP/symlink.out" 2>&1
status=$?
set -e
[[ "$status" -eq 20 ]]
grep -Fq "path:$TEMP/partial-link" "$TEMP/symlink.out"

# Stopped containers are included by docker ps -a and block a retry.
FAKE_DOCKER_CONTAINERS="remnawave-db" \
  bash -c 'source "$1"; egamesapi_install_state_check_paths "$2"' _ \
  "$ROOT/lib/egamesapi-install-state.sh" "$TEMP/empty-state/panel" >"$TEMP/container.out" 2>&1 && {
    echo "Expected stopped container to require recovery." >&2
    exit 1
  }
grep -Fq "container:remnawave-db" "$TEMP/container.out"
grep -Fq "Automatic resume is not implemented" "$TEMP/container.out"

# Data volumes alone block a retry even when the containers are absent.
FAKE_DOCKER_VOLUMES="remnawave_db_data" \
  bash -c 'source "$1"; egamesapi_install_state_check_paths "$2"' _ \
  "$ROOT/lib/egamesapi-install-state.sh" "$TEMP/empty-state/panel" >"$TEMP/volume.out" 2>&1 && {
    echo "Expected existing volume to require recovery." >&2
    exit 1
  }
grep -Fq "volume:remnawave_db_data" "$TEMP/volume.out"

# A daemon/inventory failure is UNKNOWN and must fail closed.
set +e
FAKE_DOCKER_INFO_STATUS=1 egamesapi_install_state_check_paths "$TEMP/empty-state/panel" >"$TEMP/daemon.out" 2>&1
status=$?
set -e
[[ "$status" -eq 20 ]]
grep -Fq "Docker is installed but its daemon cannot be queried" "$TEMP/daemon.out"

# A failed container inventory is also UNKNOWN.
cat >"$TEMP/bin/docker" <<'BROKEN'
#!/usr/bin/env bash
case "${1:-}" in
  info) exit 0 ;;
  ps) exit 1 ;;
  *) exit 0 ;;
esac
BROKEN
chmod 0755 "$TEMP/bin/docker"
set +e
egamesapi_install_state_check_paths "$TEMP/empty-state/panel" >"$TEMP/inventory.out" 2>&1
status=$?
set -e
[[ "$status" -eq 20 ]]
grep -Fq "Docker container inventory failed" "$TEMP/inventory.out"

# Failure to enumerate Docker volumes is UNKNOWN and must fail closed.
cat >"$TEMP/bin/docker" <<'BROKEN_VOLUME'
#!/usr/bin/env bash
case "${1:-}" in
  info) exit 0 ;;
  ps) exit 0 ;;
  volume) exit 1 ;;
  *) exit 2 ;;
esac
BROKEN_VOLUME
chmod 0755 "$TEMP/bin/docker"
set +e
egamesapi_install_state_check_paths "$TEMP/empty-state/panel" >"$TEMP/volume-inventory.out" 2>&1
status=$?
set -e
[[ "$status" -eq 20 ]]
grep -Fq "Docker volume inventory failed" "$TEMP/volume-inventory.out"

echo "eGamesAPI installation-state guard tests passed."
