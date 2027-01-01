#!/usr/bin/env bash
# Shared fail-closed gate for the MTProxyL-owned installer stages.
# This guard selects no provider and performs no runtime discovery or mutation.
sd_require_ingress_provider_stage() {
  local stage="${1:-}" provider="${INGRESS_PROVIDER:-}"

  case "$provider" in
    MTPROXYL_MANAGED)
      case "$stage" in
        mtproxyl|haproxy|haproxy-bootstrap) return 0 ;;
        *)
          die "Unsupported MTProxyL-managed ingress stage: $stage"
          return 1
          ;;
      esac
      ;;
    EXTERNAL_HAPROXY)
      die "EXTERNAL_HAPROXY is selected; refusing MTProxyL-owned stage '$stage'. Independent HAProxy provisioning is not implemented yet."
      return 1
      ;;
    "")
      die "INGRESS_PROVIDER is not resolved. Run the provider-aware proxy-stack workflow or explicitly configure config/ingress.env before invoking a direct ingress stage."
      return 1
      ;;
    *)
      die "Unsupported INGRESS_PROVIDER: $provider"
      return 1
      ;;
  esac
}
