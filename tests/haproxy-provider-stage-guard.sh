#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
GUARD="$ROOT/lib/ingress/provider-stage-guard.sh"

run_guard() {
  local provider="$1" stage="$2"
  INGRESS_PROVIDER="$provider" bash -c '
    die() { printf "%s\\n" "$*" >&2; exit 1; }
    source "$1"
    sd_require_ingress_provider_stage "$2"
  ' _ "$GUARD" "$stage" 2>&1
}

for stage in mtproxyl haproxy haproxy-bootstrap; do
  INGRESS_PROVIDER=MTPROXYL_MANAGED bash -c '
    die() { printf "%s\\n" "$*" >&2; exit 1; }
    source "$1"
    sd_require_ingress_provider_stage "$2"
  ' _ "$GUARD" "$stage" >/dev/null
done

for stage in mtproxyl haproxy haproxy-bootstrap; do
  if run_guard EXTERNAL_HAPROXY "$stage"; then
    echo "FAIL: EXTERNAL_HAPROXY reached MTProxyL-owned stage $stage" >&2
    exit 1
  fi
done
if run_guard "" haproxy; then
  echo "FAIL: unresolved provider reached direct HAProxy stage" >&2
  exit 1
fi
if run_guard UNKNOWN haproxy; then
  echo "FAIL: invalid provider reached direct HAProxy stage" >&2
  exit 1
fi

grep -Fq 'sd_require_ingress_provider_stage mtproxyl' "$ROOT/modules/04-mtproxyl.sh"
grep -Fq 'sd_require_ingress_provider_stage haproxy' "$ROOT/modules/05-haproxy.sh"
grep -Fq 'sd_require_ingress_provider_stage haproxy-bootstrap' "$ROOT/modules/13-haproxy-bootstrap.sh"

echo "HAProxy provider stage guard tests passed."
