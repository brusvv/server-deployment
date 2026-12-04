#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

bash tests/ci-fast.sh
bash tests/ci-integration.sh

echo "All local CI suites passed."
