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

The target for this deployment is **MTProxyL's own embedded HAProxy** as the single SNI multiplexer and TLS holder for both Selfmask and WEB:

- `FRONT_SERVER=haproxy` — selects MTProxyL's integrated HAProxy service `mtproxyl-haproxy.service`.
- `NGINX_CUSTOM_ENABLED=true` — the exact active custom HAProxy configuration is the file Server Deployment may patch.
- `SELFMASK_ENABLED=true` — Selfmask remains served by the same HAProxy process.
- `WEB_LAYOUT=shared`, `PROXY_MODE=combined`, `WEB_ENABLED=true` — WEB and FakeTLS/MTProto share the public port, distinguished by SNI.
- `WEB_FRONTEND` is not the selector for this topology. Do not set `WEB_FRONTEND=haproxy-nginx`: that mode is for `FRONT_SERVER=nginx` with an external HAProxy in front of MTProxyL Nginx. It is not the one-daemon embedded-HAProxy design.

The earlier design assumption that `haproxy-nginx` was needed to preserve Selfmask was incorrect. With `FRONT_SERVER=haproxy`, the pinned upstream's `_front_haproxy_conf()` generates both the Selfmask and WEB frontends in the same HAProxy configuration. The `web_preflight_problems()` restriction for `WEB_FRONTEND=haproxy` applies to the `FRONT_SERVER=nginx` path and does not describe this embedded-HAProxy path.

Relevant pinned upstream behavior:
- `web enable` is a supported CLI command (`handle_web_command` dispatches `enable` to `web_enable`).
- In shared mode, `mtproxyl_public` binds `PROXY_PORT`, inspects the TLS ClientHello, sends the WEB SNI branch to `mtproxyl_web_tls`, and sends all other traffic to `mtproxyl_mtproto`.
- `mtproxyl_web_tls` sends PROXY v1 to `127.0.0.1:WEB_TLS_PORT` (default `15444`). The same HAProxy process has a loopback `frontend mtproxyl_web` on that port with `accept-proxy ssl`; it terminates WEB TLS and routes HTTP to `backend mtproxyl_web`.
- `backend mtproxyl_web` forwards to the Telemt WEB HTTP listener (default `WEB_LISTEN_ADDR:WEB_LISTEN_PORT`, normally `127.0.0.1:15080`) **without** a PROXY header because the Telemt WEB listener is configured with `proxy_protocol=false`.
- `mtproxyl_mtproto` sends PROXY v1 to the private Telemt MTProto listener (default `WEB_LISTEN_ADDR:WEB_MTPROXY_PORT`, normally `127.0.0.1:15443`), which is configured to accept PROXY protocol.
- `mtproxyl_selfmask` remains a separate loopback TLS frontend in the same HAProxy process, normally `127.0.0.1:8444`, routed to the site's static-file backend. When configured for Let's Encrypt, `mtproxyl_http` also remains in this same config for HTTP-01 and redirect/reject handling.
- `web_enable()` regenerates the Telemt configuration, restarts the engine, prepares the WEB snapshot and runs the configured front-holder lifecycle. Since the holder is the embedded HAProxy, the generated active config must be checked and reconciled through the MTProxyL custom-config lifecycle; Server Deployment must not replace its unowned sections.

This has a material migration consequence: the bootstrap Telemt listener on public `:24443` is not the final shared-mode MTProto listener. Enabling shared WEB moves the engine to its private MTProto listener (normally `127.0.0.1:15443`). The final HAProxy SNI default backend must target that private endpoint with `send-proxy`. Existing direct links using public `:24443` must be treated as a separate compatibility/migration concern, not assumed to survive the transition.

## 3. Final intended traffic graph

```text
Internet TCP/443
  -> one MTProxyL-managed HAProxy process (mtproxyl-haproxy.service)
       |
       +-- Remnawave SNI allowlist
       |      -> backend remnawave_xray, send-proxy
       |      -> 127.0.0.1:1443, dedicated Xray VLESS/REALITY inbound
       |      -> existing REALITY fallback /dev/shm/nginx.sock
       |
       +-- WEB SNI (WEB_DOMAIN)
       |      -> backend mtproxyl_web_tls, send-proxy
       |      -> same HAProxy: frontend mtproxyl_web
       |         127.0.0.1:WEB_TLS_PORT, accept-proxy ssl
       |      -> backend mtproxyl_web
       |      -> Telemt WEB listener 127.0.0.1:WEB_LISTEN_PORT
       |
       +-- default / FakeTLS SNI
              -> backend mtproxyl_mtproto, send-proxy
              -> Telemt MTProto listener 127.0.0.1:WEB_MTPROXY_PORT

Same HAProxy process:
  - Selfmask TLS: 127.0.0.1:SELFMASK_NGINX_BACKEND_PORT (default 8444)
  - HTTP/ACME: public :80 when Let's Encrypt is configured
```

The actual generated ports and bind addresses must be read from the installed pinned MTProxyL `settings.conf` and generated config. Defaults are not evidence of live values. The `:15444` receiver is a loopback HAProxy frontend, not an Nginx listener or a second HAProxy daemon.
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
- The managed Config Profile workflow is implemented in `lib/routing/haproxy_xray_inbound.py`. It selects the profile explicitly and adds/removes the second inbound through the supported Config Profile API (GET / PATCH); it does not edit generated Node Xray files.
- The helper clones the selected source VLESS/TCP/REALITY inbound, preserving its REALITY privateKey, shortIds, serverNames, fallback, sniffing and client provisioning settings. It changes only the clone's tag, bind address, port and `streamSettings.sockopt.acceptProxyProtocol=true`.
- The new inbound is fixed to `127.0.0.1:1443`. The source public inbound on `:443` remains unchanged and must not accept PROXY protocol.
- Before PATCH the helper runs a full candidate `xray run -test -config=stdin:` inside `remnanode`, writes a root-only full-profile backup, re-reads the profile to enforce optimistic concurrency, then PATCHes and verifies the read-back. Ambiguous API responses are reconciled by reading the profile again; the tool never blindly retries.
- The helper refuses to adopt or remove an untracked inbound and removes only the exact inbound fingerprint it previously created. Profile assignment must be dedicated to the intended disposable/test Node; if the profile is shared, stop and create/use a dedicated profile first.
- Config Profile preparation does **not** activate the inbound on a Node or in an Internal Squad, edit a Host, edit `services.env`, restart Xray, or alter HAProxy/firewall state. These are separate, explicitly verified steps.
- Dedicated inbound exists on exactly `127.0.0.1:1443`, enabled on the intended local Node.
- Its effective Config Profile has `sockopt.acceptProxyProtocol=true`.
- The Node has restarted/redeployed with that profile and remains Online.
- The dedicated inbound is confirmed after restart, not merely present in an unsaved editor.
- Existing public :443 inbound remains separate and must not accept PROXY protocol.
- HAProxy's Remnawave backend targets only `127.0.0.1:1443` and uses one matching PROXY protocol version.
- The current REALITY `xver=1` is the reverse Xray-to-Nginx fallback leg; it is not proof of HAProxy-to-Xray PROXY acceptance.
- No Host may expose port 1443 publicly. Remnawave Host must use public port 443 after cutover.
- Host API mutation is not implemented/authorized by this design. The manager must present the exact manual Panel steps and require a separate read-back attestation.


### B.1 Agreed migration shape: parallel inbounds first, single inbound after acceptance

The rehearsal deliberately uses two Config Profile inbounds:

- Existing `Steal`: public `:443`, normal VLESS/REALITY, no inbound PROXY acceptance. Keep it unchanged while validating the new route.
- Managed `Steal-Haproxy`: `127.0.0.1:1443`, VLESS/REALITY clone with `acceptProxyProtocol=true`. Enable it separately on the disposable Node and in the same Internal Squad(s); the manager's Config Profile PATCH does not perform these actions.

During bootstrap, keep the public Host on `Steal` and test the HAProxy → `Steal-Haproxy` path through the temporary SNI ingress. After client-level acceptance, cut public `:443` over to the MTProxyL-managed HAProxy and move the Host to `Steal-Haproxy`, retaining external Host port `443`. The loopback backend port must never be exposed.

After a stable accepted cutover, a separate consolidation operation may remove the legacy public `Steal` definition. The intended single-inbound state is the existing `Steal-Haproxy` backend on `127.0.0.1:1443` with PROXY acceptance. Keep its tag during the first consolidation to avoid an unnecessary Remnawave reference migration; renaming it to `Steal` is optional and requires a separate inventory/update of every Host, Squad and other tag-based reference.

The current helper's `remove` action removes the managed `Steal-Haproxy` inbound. It is **not** the consolidation operation and must not be used after cutover. Consolidation needs its own preview/apply/rollback workflow: complete profile backup, reference inventory, candidate Xray test, optimistic-concurrency check, supported API PATCH, read-back and real client verification. It must remove only the legacy `Steal` inbound and preserve the active loopback backend. Until that workflow is implemented and tested, keep both definitions in the Profile even after the public cutover; do not improvise consolidation through the helper.

### C. MTProxyL / WEB
- Installed MTProxyL version and commit match the reviewed pinned version.
- `FRONT_SERVER=haproxy`, `NGINX_CUSTOM_ENABLED=true`, `SELFMASK_ENABLED=true`.
- `WEB_LAYOUT=shared`, `PROXY_MODE=combined`, `WEB_ENABLED=true`; WEB domain is configured and differs from the FakeTLS/Selfmask domain.
- Do not select `WEB_FRONTEND=haproxy-nginx`: it is the separate external-HAProxy-to-Nginx path and is not used by the embedded HAProxy holder.
- In this native embedded-HAProxy path, `web_public_port()` resolves to `PROXY_PORT` and `web_port_is_443()` requires `443`. Therefore `PROXY_PORT=24443` is not a supported WEB shared-mode staging port. Do not claim official WEB client acceptance on `:24443`.
- WEB DNS A/AAAA, certificate/ACME prerequisites and public reachability are verified for the actual deployment's DNS topology. If DNS is behind a CDN/proxy, explicitly validate the upstream's documented mode instead of pretending the origin A record must equal this VPS.
- `checks/mtproxyl-web-preflight.py` passes against the intended pre-enable state before any disruptive port handover. It verifies the reviewed MTProxyL version/commit marker and exact Git blob hashes for the six renderer/lifecycle source files, explicit `WEB_ENABLED=false` / `WEB_LAYOUT=shared` / `PROXY_MODE=mtproto` settings, loopback-only Telemt WEB bind, target `:443`, SNI separation, DNS A/certificate/key prerequisites, current Xray/Telemt/bootstrap ownership, free WEB private ports, protection side effects, active HAProxy syntax and systemd binary/config identity. It is read-only and does not authorize `web enable` or cutover. Mocked tests cover no-file-mutation and negative cases; they do not prove provider-side TCP/80, full IPv6/CDN behavior, live ACME issuance or WEB traffic. Pinned MTProxyL exposes no separate `web check` / dry-run command; `web enable` is mutating and must not be used as a preflight.
- Telemt version supports the selected WEB carrier and config keys.
- WEB TLS listener and Telemt WEB/MTProto private listeners are free, correct and reachable.
- The manager must not guess ports; it reads the post-`web enable` settings/config and validates exact endpoints.
- With Selfmask enabled, missing WEB SANs can make upstream `web enable` run `_web_obtain_cert()` → `_selfmask_obtain_cert()` → temporary ACME-only HAProxy config on :80. Verify port-80 DNS/firewall reachability and preserve the existing config for restoration.

### D. HAProxy candidate
- Exactly one managed `mtproxyl_public` frontend owns the candidate public bind `:443`.
- SNI routing precedence is explicit: Remnawave allowlist first, WEB domain next, MTProto default last.
- WEB SNI backend is `mtproxyl_web_tls` to the same HAProxy process's loopback `mtproxyl_web` frontend at the actual `WEB_TLS_PORT`, using `send-proxy`; the receiver must use `accept-proxy ssl`.
- The `mtproxyl_web` HTTP backend must target the actual Telemt WEB listener at `WEB_LISTEN_ADDR:WEB_LISTEN_PORT` without `send-proxy`.
- MTProto backend is `mtproxyl_mtproto` to the actual private Telemt listener at `WEB_LISTEN_ADDR:WEB_MTPROXY_PORT` with `send-proxy`.
- Remnawave backend is loopback Xray with `send-proxy`.
- Selfmask remains on the same HAProxy process via `mtproxyl_selfmask`; its site/static backends and optional HTTP/ACME frontend remain intact.
- Generate the candidate with `checks/mtproxyl-offline-render.py`, using the exact installed pinned MTProxyL libraries. The helper is read-only with respect to active configuration and services; it does not run `mtproxyl web enable`, `nginx-config reset/recreate`, or any service lifecycle command.
- Supply both pre-WEB snapshots: `settings.conf` and the active custom HAProxy config captured before changing `PROXY_PORT` or enabling WEB. Require the active custom config to remain byte-identical to the saved config; render the old baseline from saved settings and fail closed on any unowned differences. The only allowed transition settings are `WEB_ENABLED`, `PROXY_MODE`, `PROXY_PORT`, and optional upstream initialization of `WEB_FP_SEED`.
- The helper merges only the Server Deployment-owned Remnawave route and bootstrap Telemt server line. It retains the rest of the upstream candidate and validates SNI precedence, exact WEB selectors, Xray/Telemt PROXY protocol, private WEB endpoints, Selfmask and HTTP/ACME frontends.
- The output path must be new; the helper publishes a 0600 candidate without overwriting an existing file and rechecks input hashes before publication. No active config write or service reload occurs.
- No duplicate bind on :443, no duplicate ACL/backend identifiers, no ambiguous default backend.
- HAProxy syntax check passes using the exact installed binary and separate candidate while Xray still owns public :443; `haproxy -c` must not attempt to bind.
- Mocked regression coverage is registered in `tests/mtproxyl-offline-render.py` and in Integration CI. Disposable-VM validation with real pinned MTProxyL/Telemt/HAProxy and full rollback remains mandatory; no reload during preflight.
- Existing HTTP :80 and Selfmask :8444 frontends remain intact.

### E. Live socket ownership
- Current public :443 is still owned by the expected Xray process before the cutover.
- Dedicated Xray :1443, Telemt private listeners, Nginx private WEB listener, Selfmask :8444 and HTTP :80 have expected owners.
- Candidate public :443 bind is expected to fail while Xray owns the port; do not misclassify this as a bad HAProxy config.
- No public listener is stopped during Prepare.

## 6. Apply sequence (maintenance window only)

1. Re-run all read-only preflight gates immediately before applying; invalidate stale prepared plans if settings, config hashes, listeners, service state or Node state changed.
2. Verify the existing custom HAProxy config, its owner markers and a full recovery snapshot. Record its hashes and exact :24444 bootstrap route.
3. Prepare WEB certificate prerequisites. When the Selfmask certificate does not cover WEB hostnames, pinned `web enable` can replace the active embedded HAProxy config temporarily with an ACME-only :80 config; bootstrap :24444 may be interrupted during certificate issuance. Public Xray :443 is not moved by this ACME handoff. Confirm port 80 reachability and a recovery path first.
4. Keep `NGINX_CUSTOM_ENABLED=true` and invoke pinned `mtproxyl web enable` with `PROXY_PORT=443` only after the preflight is prepared. The existing custom config is merely reactivated by `_selfmask_configure_nginx()`; it is **not** regenerated with the new WEB sections. Verify Telemt remains running, the private MTProto and WEB listeners appear, and Selfmask remains active. Confirm Xray still owns public :443.
5. Update the temporary bootstrap backend: shared WEB moves Telemt from direct :24443 to `WEB_LISTEN_ADDR:WEB_MTPROXY_PORT` (normally `127.0.0.1:15443`) and enables PROXY on that backend. A bootstrap route still targeting old :24443 without PROXY is invalid.
6. Render the new native HAProxy base config offline using the exact pinned installed MTProxyL 1.8.21 renderer, with no service reload or writes to the active config. Merge the Server Deployment Remnawave route and any retained bootstrap marker into this separate candidate. Do not use `mtproxyl selfmask nginx-config reset/recreate`: upstream replaces the custom file wholesale with the generated config, backs up only to `.bak`, and activates it immediately, which would drop managed SNI routes.
7. Validate candidate structure, route ordering, WEB TLS PROXY sender/receiver, Telemt HTTP/MTProto backend options, Selfmask/ACME sections, exact binary syntax and rollback metadata. `haproxy -c` is safe while Xray owns :443 because it validates syntax without binding; do not start/reload the candidate yet.
8. Run private endpoint probes and, on a Disposable VM, an alternate-port test copy of the candidate if full pre-cutover WEB/SNI rehearsal is required. Such a copy is test-only; official WEB client endpoint remains :443, so this is not external production WEB acceptance.
9. Confirm the exact old Xray :443 inbound can be removed without stopping the dedicated :1443 inbound or taking the Node offline. This requires a tested Remnawave-side operation; the manager must not kill `rw-core` or edit generated Node config directly.
10. During the approved maintenance window, disable/remove only the old public Xray inbound through the supported Remnawave workflow. Verify :443 is released while :1443 stays listening and the Node remains online.
11. Atomically activate the reviewed HAProxy candidate with the public bind on :443 using the existing MTProxyL-managed service lifecycle. Verify HAProxy owns :443 and all local backends.
12. Update the Remnawave Host to public port 443 (never 1443), verify the saved Host and client subscription, then perform actual external VLESS/REALITY, WEB HTTPS and Telegram MTProto tests over IPv4 and IPv6.
13. Only mark `ACTIVE` after real clients pass, Selfmask/ACME works and original client-IP expectations are measured.

Config Profile inbound add/remove is now implemented through the managed API workflow described above. The automation deliberately stops at saving and verifying the profile: Node/Core Configuration activation, Internal Squad membership and the final public Host update remain separate operator-controlled steps. Host API mutation is not implemented; the public Host must continue to expose port 443, never the internal port 1443.

## 7. Rollback contract

Rollback must be an explicit first-class operation, not a generic reinstall.

- Stop/release the final HAProxy :443 candidate before restoring the old Xray inbound.
- Restore the previous HAProxy custom config (the one that does not bind :443) from the verified backup and validate it before activating it; preserve the bootstrap :24444 route.
- Restore the previous `PROXY_PORT` value (normally 24443) and use the supported MTProxyL WEB disable/lifecycle path to return Telemt to its former direct listener. Verify the bootstrap backend/PROXY flags match the restored Telemt listener.
- Restore the previous MTProxyL settings and Telemt config snapshot using the supported MTProxyL lifecycle where possible; do not overwrite generated files while their manager is active. Never use `nginx-config reset` as an automatic rollback.
- Restore the previous public Xray :443 inbound through the supported Remnawave workflow only after HAProxy no longer owns :443; verify the Node remains Online and the loopback :1443 listener remains correct.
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

## 9. Runtime inspector and regression coverage

The inspector targets the native embedded-HAProxy topology. Its original mocked fixture had the right broad frontend/backend shape but was not fully faithful to pinned MTProxyL 1.8.21: it used an alternate WEB backend name, omitted TLS on the loopback WEB receiver, did not assert the configured WEB ports, and did not prove PROXY sender/receiver agreement.

The inspector and its fixture must explicitly verify:
- `FRONT_SERVER=haproxy`, Selfmask enabled, WEB shared mode, and custom-config mode;
- `mtproxyl_public` TCP mode, TLS ClientHello inspection, Remnawave route before WEB route, and MTProto default backend;
- `mtproxyl_web_tls` sends PROXY to `127.0.0.1:WEB_TLS_PORT`, while `frontend mtproxyl_web` binds that same loopback port with both `accept-proxy` and `ssl`;
- `backend mtproxyl_web` targets the configured Telemt WEB HTTP listener without PROXY;
- `mtproxyl_mtproto` targets the configured private MTProto listener with PROXY;
- `mtproxyl_selfmask`, `mtproxyl_site`, `mtproxyl_static`, and optional HTTP/ACME routes remain consistent;
- the Remnawave backend is exactly the configured loopback Xray endpoint and carries `send-proxy`;
- HAProxy syntax, the actual service's binary/config relationship, socket owners and local TCP reachability.

The mocked integration suite can prove command parsing, port mapping, required PROXY directives, listener ownership and read-only behavior. It does **not** prove actual HAProxy PROXY negotiation, Xray acceptance, MTProto/WEB protocol negotiation, client IP propagation, certificates, DNS, or client sessions. Those remain separate disposable-host and live end-to-end checks.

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

## Operational checkpoint — 2026-12-11 (PR #18)

This design document remains the specification for the **future disruptive public TCP/443 cutover**. It must not be read as a claim that the cutover manager or final WEB cutover is already complete.

A separate managed Config Profile helper has since been implemented in the active sibling branch `feature/mtproxyl-haproxy-nginx-inspector`. On the disposable test VPS, the operator selected the dedicated `StealConfig` profile and ran the helper's `apply` operation. The command returned:

```text
Applied: ACTIVE
backup: /var/lib/server-deployment/remnawave/config-profile-backups/haproxy-xray-inbound-add-20261210T234922Z.json
```

This confirms that the helper applied and read back the Config Profile change. It does **not** establish that the new inbound is active in the Node runtime or Internal Squads.

### Current gates after the profile apply

- [x] Dedicated disposable Config Profile `StealConfig` selected.
- [x] Managed `Steal-Haproxy` inbound added to that Config Profile at `127.0.0.1:1443` with `acceptProxyProtocol=true`.
- [x] Protected Config Profile backup created before the Panel PATCH.
- [ ] Enable `Steal-Haproxy` under the intended test Node → Core Configuration; keep `Steal` enabled.
- [ ] Add `Steal-Haproxy` to the same Internal Squad(s) as `Steal`.
- [ ] Verify Node Online and runtime listeners: existing public `:443` plus `127.0.0.1:1443`.
- [ ] Prove that TCP/1443 is not publicly reachable and is not exposed by a public Host/subscription.
- [ ] Verify actual VLESS/REALITY traffic through the temporary HAProxy bootstrap with PROXY protocol.
- [ ] Complete MTProxyL/HAProxy runtime and fault-injection/rollback rehearsal.
- [ ] Only after those gates pass, prepare a separate maintenance window for public TCP/443 cutover.

No public Host was repointed, no public port was switched, no firewall rules or PROXY flags were changed, and MTProxyL/HAProxy have not been accepted on the live test host. The helper's backup contains sensitive Config Profile data (including REALITY material); retain its root-only permissions and do not paste its contents into chat or logs.

This checkpoint supersedes any earlier status statement in this design file that the Config Profile had not yet been modified. It does not supersede the design's safety requirements or authorize the final cutover.
