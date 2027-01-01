# HAProxy ingress provider workflow contract

## Scope

WP1 defines provider selection and stage admission only. It does not install,
configure, start, stop, reload, adopt or migrate either HAProxy implementation.
It does not transfer public listeners or alter firewall, Nginx, Telemt, Xray,
MTProxyL, Remnawave or systemd state.

## Providers

- `MTPROXYL_MANAGED`: MTProxyL owns its HAProxy binary, unit and generated
  configuration. The existing MTProxyL bootstrap and managed HAProxy stages
  remain the only permitted direct ingress stages.
- `EXTERNAL_HAPROXY`: an independently managed HAProxy is intended. WP1 does
  not provision it. The profile-level `proxy-stack` workflow may report
  `MANUAL_REQUIRED` only when no MTProxyL footprint exists. It must not start
  the MTProxyL installer or mutate the external provider.
- Missing or invalid provider selection is not treated as an implicit choice
  for an existing host. New-install defaulting and legacy runtime inference
  remain owned by `lib/haproxy_mode.py` and the profile-level resolver.

## Direct stage admission

The shared `lib/ingress/provider-stage-guard.sh` gate is required by:
- `modules/04-mtproxyl.sh` (`mtproxyl`)
- `modules/05-haproxy.sh` (`haproxy`)
- `modules/13-haproxy-bootstrap.sh` (`haproxy-bootstrap`)

These direct stages run only when `INGRESS_PROVIDER=MTPROXYL_MANAGED`.
They fail closed for `EXTERNAL_HAPROXY`, missing selection and unknown values.
The guard is intentionally read-only and has no fallback to a provider.

## Profile-level routing

`modules/15-proxy-stack.sh` remains the provider-aware profile entry point:
it performs read-only runtime discovery and resolves the provider before any
adapter preparation. For `EXTERNAL_HAPROXY`, it refuses to continue when
MTProxyL-owned files are present. With no MTProxyL footprint, it reports
`MANUAL_REQUIRED` because independent provisioning is not part of WP1.
This is not a successful external HAProxy installation.

## Acceptance boundary

WP1 proves only provider selection and direct-stage admission. It does not
prove external HAProxy provisioning, backend readiness, PROXY Protocol
compatibility, public listener ownership, ACME renewal or client traffic.
Those remain WP2-WP4 work and must be tested on a disposable Ubuntu 24.04 host
before any production cutover.
