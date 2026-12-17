# HAProxy → Xray PROXY protocol CI acceptance

**Scope:** isolated CI-only loopback integration. No production Node, Remnawave Panel, MTProxyL installation, public listener, firewall, or VPS is touched.

## What the test runs

`tests/haproxy-xray-proxy-protocol-wire.py` starts:

1. The latest official Xray Linux amd64 release, downloaded from the XTLS/Xray-core release endpoint. CI verifies the archive against the release's `SHA2-256` digest sidecar before executing it.
2. A real HAProxy process with two independent TCP frontends:
   - backend server configured with `send-proxy` (PROXY v1);
   - backend server configured with `send-proxy-v2` (PROXY v2).
3. An isolated Xray `dokodemo-door` inbound bound only to 127.0.0.1, with `streamSettings.sockopt.acceptProxyProtocol=true`, forwarding to a local TCP echo fixture.

For both HAProxy frontends, the test sends an application payload and requires the echo response to return through Xray. It also sends application bytes directly to the Xray listener without a PROXY preamble and verifies that those bytes do not reach the echo target.

## Evidence boundary

A passing run establishes that the tested Xray release accepts PROXY v1 and v2 on an inbound with `acceptProxyProtocol=true`, and that real HAProxy can deliver application data through that receiver.

It does **not** establish:

- VLESS authentication or VLESS/REALITY handshake acceptance;
- correctness of the production `Steal-Haproxy` Config Profile on a live Node;
- REALITY fallback to Nginx;
- preservation of the actual public client IP through fallback or upstream headers;
- compatibility of every Xray version bundled by every Remnawave Node;
- end-to-end client traffic acceptance.

Those remain separate acceptance stages. In particular, the CI fixture uses `dokodemo-door` as a transparent TCP relay because it allows the PROXY parser and byte-forwarding behavior to be tested independently of VLESS credentials and REALITY cryptographic parameters.

## Version policy

The CI job deliberately follows the latest official Xray release instead of pinning a core version. The exact reported version is printed in the workflow log. The downloaded archive is checked against its published SHA2-256 sidecar before extraction. This is a moving compatibility check, not a reproducible test against the exact Xray build deployed by a particular Remnawave Node.

## Safety

The test uses dynamically allocated loopback ports and temporary files. Both HAProxy and Xray are terminated in cleanup handlers. No system service is installed or restarted, and no active configuration is read or modified.
