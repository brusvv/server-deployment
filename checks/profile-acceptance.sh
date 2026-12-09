#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT"
source "$ROOT/lib/common.sh"
source "$ROOT/lib/config.sh"
load_config
exec python3 "$ROOT/checks/profile_acceptance.py" "$@"
