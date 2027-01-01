# External HAProxy / MTProxyL Nginx configuration contract

- Status: **PARTIAL — static fragment validator implemented; provisioning and runtime acceptance remain BLOCKED**
- Date: 2027-01-01
- Branch: `work/vps2-extendedplus-final-audit-20261229`

## Scope

This contract covers the narrow MTProxyL `external-nginx` topology for shared TCP/SNI mode. It is not a complete independent HAProxy deployment implementation.

The exact reviewed upstream source is MTProxyL commit
`a21b81cfcf6168a920176ffab197b8d7d2effb15` (the repository's 1.9.7 pin).
Its `web frontend external-nginx` mode selects MTProxyL Nginx as the TLS/site
backend while an independently managed HAProxy owns the public TCP listener.
The generated `web haproxy-config` fragment has these properties:

- one public TCP bind on port 443;
- SNI selects the WEB backend; other TLS traffic falls back to MTProto;
- WEB is forwarded to `127.0.0.1:15444` with PROXY protocol;
- MTProto is forwarded to `127.0.0.1:15443` with PROXY protocol;
- external HAProxy does not terminate TLS or own certificate renewal;
- MTProxyL Nginx remains responsible for TLS, Selfmask and ACME HTTP-01.

The exact values are upstream defaults and are not assumed to be universal. The
validator accepts explicit expected ports so a later integration can bind them
to validated MTProxyL settings.

## Implemented

`lib/external_haproxy_config.py` validates the generated fragment without
executing it or changing host state. It rejects missing/duplicate sections,
unexpected frontends/listeners, wrong public port, TLS termination in external
HAProxy, non-loopback backend endpoints, missing PROXY protocol, and malformed
input. It returns `READY` only for the expected shared external-nginx topology.

The same module now has a pure renderer that adds the Server Deployment
Remnawave SNI ACL and Xray backend to a clean upstream fragment. It places the
Remnawave route before the WEB route, preserves MTProto as the default backend,
requires a loopback Xray target, and adds `send-proxy` only when the caller
explicitly supplies the boolean attestation. It rejects duplicate or
overlapping domains and refuses to re-apply over an existing managed route.

The fixture suite is `tests/external-haproxy-config.py`; it covers both
validation and route rendering.

## Explicitly not implemented

- installing or updating an independent HAProxy binary;
- creating or changing a systemd unit;
- changing MTProxyL's `WEB_FRONTEND` setting;
- enabling WEB or changing Nginx listeners;
- binding or migrating public port 443;
- ACME issuance/renewal runtime checks;
- service rollback or power-loss recovery;
- end-to-end Remnawave/Xray, MTProto, WEB and Selfmask traffic acceptance.

No compatibility pin is promoted from `blocked` to `verified` by these fixture
tests. No production service, config, firewall, Panel or VPS state was changed.

## Required next integration gates

1. Read-only inspect MTProxyL version, settings, listener and service ownership.
2. Require an explicit operator-confirmed maintenance transition before changing
   `WEB_FRONTEND` or the MTProxyL front holder.
3. Back up the exact settings/config/unit files and persist a transaction record.
4. Obtain the fragment from the pinned local MTProxyL CLI and validate it with
   this module before any external HAProxy write.
5. Provision only a distinct project-owned binary/config/unit; never overwrite
   distro `/etc/haproxy/haproxy.cfg` or MTProxyL-owned files.
6. Validate with the exact selected HAProxy binary, apply with one owner per
   endpoint, then verify process/config/listener identity.
7. Fault-inject every persistence/service boundary and prove rollback.
8. Complete disposable Ubuntu 24.04 runtime tests for ACME, Selfmask, WEB,
   MTProto, Remnawave SNI and Xray PROXY traffic before changing compatibility
   status.
