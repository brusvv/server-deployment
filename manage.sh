#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

# Explicit arguments select the non-interactive CLI. No arguments preserve the
# existing interactive TUI entrypoint and its terminal/bootstrap behaviour.
if (($# > 0)); then
  exec bash "$ROOT_DIR/installer/management-cli.sh" "$@"
fi
exec bash "$ROOT_DIR/installer/manage.sh"
