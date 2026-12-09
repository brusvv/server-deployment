# SNI Cutover Manager — design and safety contract

**Branch:** `feature/sni-cutover-manager-design`  
**Base:** `feature/mtproxyl-runtime-inspector` at `b014783a6cf30150281cc76b1a72763a675d6d95`  
**Status:** design checkpoint only; no cutover code, VPS action, merge or deployment.

## 1. Purpose

Define a separate, explicitly confirmed maintenance operation that transitions the current bootstrap topology to one public TCP/443 SNI ingress owned by the existing MTProxyL-managed HAProxy service.

The manager must never infer readiness from a successful TCP connect alone. It must distinguish:
- local static/runtime readiness;
- operator-attested Remnawave Config Profile state;
- external DNS/TLS/client acceptance;
- permission to perform the disruptive public-port handover.

The existing read-only runtime inspector remains read-only. It is not an apply command and must not be treated as a cutover authorization by itself.

## 2. Correct pinned MTProxyL 1.8.21 WEB topology

The pinned upstream is `Liafanx/MTProxyL` commit `10b789b29a079be295a3bf850660832716a8bb83`.

For the deployment where Selfmask must remain enabled, use:

- `FRONT_SERVER=haproxy` — MTProxyL's embedded HAProxy service.
- `WEB_FRONTEND=haproxy-nginx` — HAProxy owns the public TCP port; MTProxyL Nginx continues to terminate WEB TLS and serve Selfmask/WEB.
- `WEB_LAYOUT=shared`.
- `PROXY_MODE=combined` / `WEB_ENABLED=true` after the maintenance gate.

Do **not** use `WEB_FRONTEND=haproxy` for this topology: pinned upstream `web_preflight_problems()` rejects that mode when `SELFMASK_ENABLED=true`. The `haproxy-nginx` mode explicitly keeps Nginx as the TLS terminator and supports the active Selfmask frontend.

Relevant pinned upstream behavior:
- `web enable` is a supported CLI command (`handle_web_command` dispatches `enable` to `web_enable`).
- `web haproxy-config` prints the required HAProxy fragment; it does not apply that fragment to the custom config automatically.
- `web_frontend_is_haproxy_nginx()` treats HAProxy as the public frontend and Nginx as the WEB TLS backend.
- In shared mode, Telemt's MTProto listener moves to `WEB_MTPROXY_PORT` (default `15443`) on the configured private/loopback address and expects PROXY protocol.
- WEB HTTP processing uses the Telemt `web` listener (default `15080`); the Nginx TLS frontend defaults to `WEB_TLS_PORT=15444` and accepts PROXY protocol.
- `web_haproxy_config()` emits the shared public SNI frontend with WEB route to `mtproxyl_web_nginx`, plus MTProto default backend `mtproxyl_mtproto`; both backends send PROXY protocol.
- `web_enable()` regenerates the Telemt config, restarts the engine, prepares the WEB snapshot and configures/restarts the managed Nginx frontend. With an HAProxy frontend it warns that HAProxy may still need its fragment applied.

This has a material migration consequence: the current bootstrap Telemt listener on `:24443` is not the final shared-mode MTProto listener. Enabling shared WEB moves the engine to its private MTProto listener (normally `127.0.0.1:15443`); the HAProxy default backend must be changed to that endpoint with `send-proxy`. Existing direct links using public `:24443` must be treated as a separate compatibility/migration concern, not assumed to survive the transition.

## 3. Final intended traffic graph

```text
Internet TCP/443
  -> existing MTProxyL-managed HAProxy (mtproxyl-haproxy.service)
       |
       +-- Remnawave SNI allowlist
       |      -> 127.0.0.1:1443 + send-proxy
       |      -> dedicated Xray VLESS/REALITY inbound
       |      -> existing REALITY fallback /dev/shm/nginx.sock
       |
       +-- WEB SNI (WEB_DOMAIN)
       |      -> 127.0.0.1:15444 + send-proxy
       |      -> MTProxyL Nginx TLS frontend (accept-proxy)
       |      -> Telemt WEB listener 127.0.0.1:15080
       |
       +-- default / FakeTLS SNI
              -> 127.0.0.1:15443 + send-proxy
              -> Telemt MTProto listener (PROXY protocol enabled)

Separate existing services:
  - Selfmask HTTP frontend :80 (subject to the current ACME/firewall design)
  - Selfmask private Nginx frontend 127.0.0.1:8444
```

The actual generated ports and bind addresses must be read from the installed pinned MTProxyL `settings.conf` and generated configuration. Defaults are not evidence of live values.

## 4. State machine

The manager should expose a small state-driven menu, not a flat list of enable/disable buttons:

1. `AUDIT_ONLY` — collect read-only state and report missing prerequisites.
2. `PREPARED` — backups and candidate configs are staged; active listeners remain unchanged.
3. `READY_FOR_MAINTENANCE` — all hard gates pass; display exact changes and rollback command.
4. `CUTOVER_IN_PROGRESS` — entered only after explicit typed confirmation and maintenance acknowledgement.
5. `ACTIVE` — HAProxy owns public TCP/443 and all local post-checks pass.
6. `ROLLBACK_REQUIRED` / `ROLLED_BACK` — fail closed; do not silently retry or perform partial repair.

Actions shown should depend on state: Inspect, Prepare, Apply cutover, Verify, Roll back. Do not show contradictory Enable and Disable choices together.

## 5. Hard preflight gates

All gates below are mandatory before any operation releases the existing Xray :443 listener.

### A. Backup and recovery
- Create a timestamped root-only snapshot of the current MTProxyL settings, custom HAProxy config, systemd unit/drop-ins, Remnawave-related local config, `services.env`, firewall state and current listener inventory.
- Preserve owner, group, mode, symlink target and checksum.
- Verify every expected backup file exists and is readable; do not accept an empty backup manifest.
- Record the exact current Xray :443 owner and a reproducible way to restore the old listener.
- Keep the rollback materials outside paths rewritten by MTProxyL.
- Require out-of-band VPS access / provider console availability to be operator-attested.

### B. Remnawave / Xray
- Dedicated inbound exists on exactly `127.0.0.1:1443`, enabled on the intended local Node.
- Its effective Config Profile has `sockopt.acceptProxyProtocol=true`.
- The Node has restarted/redeployed with that profile and remains Online.
- The dedicated inbound is confirmed after restart, not merely present in an unsaved editor.
- Existing public :443 inbound remains separate and must not accept PROXY protocol.
- HAProxy's Remnawave backend targets only `127.0.0.1:1443` and uses one matching PROXY protocol version.
- The current REALITY `xver=1` is the reverse Xray-to-Nginx fallback leg; it is not proof of HAProxy-to-Xray PROXY acceptance.
- No Host may expose port 1443 publicly. Remnawave Host must use public port 443 after cutover.
- Host API mutation is not implemented/authorized by this design. The manager must present the exact manual Panel steps and require a separate read-back attestation.

### C. MTProxyL / WEB
- Installed MTProxyL version and commit match the reviewed pinned version.
- `FRONT_SERVER=haproxy`, `NGINX_CUSTOM_ENABLED=true`, `SELFMASK_ENABLED=true`.
- `WEB_FRONTEND=haproxy-nginx`, `WEB_LAYOUT=shared`, WEB domain is configured and differs from the FakeTLS/Selfmask domain.
- WEB DNS A/AAAA, certificate/ACME prerequisites and public reachability are verified for the actual deployment's DNS topology. If DNS is behind a CDN/proxy, explicitly validate the upstream's documented mode instead of pretending the origin A record must equal this VPS.
- WEB preflight passes using the pinned MTProxyL CLI without taking over public :443.
- Telemt version supports the selected WEB carrier and config keys.
- WEB TLS listener and Telemt WEB/MTProto private listeners are free, correct and reachable.
- The manager must not guess ports; it reads the post-`web enable` settings/config and validates exact endpoints.

### D. HAProxy candidate
- Exactly one managed `mtproxyl_public` frontend owns the candidate public bind in the candidate config.
- SNI routing precedence is explicit: Remnawave allowlist first, WEB domain next, MTProto default last.
- WEB backend is `mtproxyl_web_nginx` to the actual loopback Nginx TLS listener with `send-proxy`.
- MTProto backend is `mtproxyl_mtproto` to the actual loopback MTProto listener with `send-proxy`.
- Remnawave backend is loopback Xray with `send-proxy`.
- No duplicate bind on :443, no duplicate ACL/backend identifiers, no ambiguous default backend.
- HAProxy syntax check passes using the exact installed binary and candidate config.
- A dry-run service invocation confirms the exact unit/binary/config relationship; no reload during preflight.
- Existing HTTP :80 and Selfmask :8444 frontends remain intact.

### E. Live socket ownership
- Current public :443 is still owned by the expected Xray process before the cutover.
- Dedicated Xray :1443, Telemt private listeners, Nginx private WEB listener, Selfmask :8444 and HTTP :80 have expected owners.
- Candidate public :443 bind is expected to fail while Xray owns the port; do not misclassify this as a bad HAProxy config.
- No public listener is stopped during Prepare.

## 6. Apply sequence (maintenance window only)

1. Re-run all read-only preflight gates immediately before applying; invalidate stale prepared plans if settings, config hashes, listeners, service state or Node state changed.
2. Write and validate a candidate config beside the active config; preserve the current active config and backup.
3. Invoke pinned `mtproxyl web enable` only after all WEB prerequisites pass. Verify Telemt remains running, the private MTProto and WEB listeners appear, Nginx WEB TLS listener accepts PROXY, Selfmask remains active, and MTProxyL reports WEB enabled.
4. Re-read settings and generated runtime config. Do not rely on expected defaults or only the CLI exit code.
5. Build the final HAProxy candidate with the three SNI branches and verify syntax.
6. Confirm the exact old Xray :443 inbound can be stopped without stopping the dedicated :1443 inbound or taking the Node offline. This requires a tested Remnawave-side operation; the manager must not kill `rw-core` or edit generated Node config directly.
7. During the approved maintenance window, disable/remove only the old public Xray inbound through the supported Remnawave workflow. Verify :443 is released while :1443 stays listening and the Node remains online.
8. Atomically activate the final HAProxy config using the existing MTProxyL-managed service lifecycle. Reload/start and verify HAProxy owns public :443.
9. Verify local backends and route ordering. If any hard check fails, initiate rollback immediately.
10. Update the Remnawave Host to public port 443 (never 1443), verify the saved Host and client subscription, then perform actual external client tests.
11. Only mark `ACTIVE` after real VLESS/REALITY, WEB HTTPS and Telegram MTProto client sessions pass.

No automatic Host update or Config Profile update may be claimed until a supported, tested Remnawave API workflow exists.

## 7. Rollback contract

Rollback must be an explicit first-class operation, not a generic reinstall.

- Restore the previous HAProxy custom config from the verified backup and validate it before reload.
- Restore the previous MTProxyL settings and Telemt config snapshot using the supported MTProxyL lifecycle where possible; do not overwrite generated files while their manager is active.
- If WEB shared mode was enabled, disable it only after the previous route/listener topology can accept the returning MTProto traffic. Upstream `web disable` refuses while HAProxy owns shared :443; rollback ordering must first restore the previous HAProxy ingress or temporarily release its bind in a controlled sequence.
- Restore the previous public Xray :443 inbound through the supported Remnawave workflow and verify the Node remains Online.
- Restore `services.env` flags to their exact pre-cutover values.
- Restore only firewall rules introduced by this operation; do not flush UFW/nftables or overwrite unrelated rules.
- Verify Xray :443, Xray :1443 (if still intended), Telemt direct/bootstrap endpoint, Selfmask :80/:8444, Panel HTTPS and Node health.
- If rollback cannot restore the expected listener ownership, stop and report manual recovery steps. Never claim rollback success based only on command exit status.

## 8. External acceptance matrix

| Path | Required proof |
|---|---|
| Remnawave SNI → Xray | Actual VLESS/REALITY client session through public :443, not only TCP connect |
| PROXY protocol | Dedicated inbound accepts HAProxy PROXY header; ordinary direct inbound remains unaffected |
| REALITY fallback | Trigger actual fallback and verify expected Nginx vhost |
| Client IP | Verify actual client address at the relevant Nginx/application layer; test IPv4 and IPv6 separately |
| WEB | Browser HTTPS handshake, valid certificate, expected hostname, expected application/carrier request |
| MTProto | Actual Telegram client connects through public :443 using FakeTLS SNI |
| Selfmask | Existing HTTP/HTTPS behavior and certificate renewal path still work |
| Regression | Existing Panel HTTPS, Node Online state and unrelated services remain healthy |

A socket connect, HAProxy syntax pass, SNI ACL text match or PROXY preamble smoke test is not a substitute for these end-to-end checks.

## 9. Inspector changes required before cutover implementation

The current `checks/mtproxyl-runtime-inspect.py` fixture models a different WEB topology:
- It requires a HAProxy frontend named `mtproxyl_web` and a HAProxy WEB TLS backend named `mtproxyl_web_tls`.
- It expects a WEB HTTP backend inside HAProxy.
- It does not validate `WEB_FRONTEND=haproxy-nginx`.
- Its fixture therefore does not represent the pinned MTProxyL 1.8.21 `haproxy-nginx` mode required to retain Selfmask.

Before reusing the inspector as a cutover gate, add a pinned-upstream fixture for `haproxy-nginx`:
- validate `mtproxyl_public` SNI route to `mtproxyl_web_nginx`;
- validate `send-proxy` on that backend and the configured Nginx WEB TLS listener at `WEB_TLS_PORT`;
- validate `mtproxyl_mtproto` targets the configured private MTProto listener and sends PROXY;
- validate Selfmask frontend and backend against the generated upstream config;
- validate Remnawave route order and its dedicated Xray backend;
- fail closed for unsupported `WEB_FRONTEND` values or topology mismatches.

The existing inspector's `READY WITH WARNINGS` exit code is intentionally not a cutover authorization. A separate cutover gate must require zero BLOCK and zero WARN, plus the external and operator attestations above.

## 10. Explicit non-goals

- No public :443 change during design, inspect or prepare.
- No killing/restarting Xray to free a port.
- No direct editing of Remnawave-generated Xray config.
- No second independent HAProxy daemon.
- No automatic UFW/nftables rewrite.
- No exposing loopback port 1443 or WEB private listeners publicly.
- No automatic Remnawave Host or Config Profile mutation until supported API behavior is proven.
- No PR merge or VPS deployment as part of this design checkpoint.
