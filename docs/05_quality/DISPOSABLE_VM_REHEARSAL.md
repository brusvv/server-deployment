# Disposable VM rehearsal — MTProxyL shared WEB / HAProxy SNI cutover

**Status:** procedure prepared; execution not performed.  
**Target upstream:** MTProxyL 1.8.21, commit `10b789b29a079be295a3bf850660832716a8bb83`.  
**Scope:** one isolated test host, native embedded HAProxy, Telemt, and (for protocol acceptance) a dedicated test Remnawave Node/Panel. This is not production authorization.

## 1. Purpose and pass condition

Prove the complete lifecycle on a disposable host: bootstrap baseline → read-only WEB preflight → WEB activation and any ACME handoff → offline native-config render/rebase → candidate validation → controlled :443 handover → protocol checks → fault injection → complete rollback.

A run passes only when every mandatory gate has recorded evidence and the original pre-rehearsal listener ownership, service state, config hashes, and client paths are restored after rollback. A green CI run, `haproxy -c`, or TCP connect alone is not a rehearsal pass.

## 2. Isolation and prerequisites

Create a new VM from a clean image matching the intended VPS OS release, architecture, kernel family, and systemd behavior. Record the image ID, OS release, kernel, architecture, package versions, and VM creation time.

Required isolation:
- Dedicated public IPv4 (and IPv6 if the target deployment will use it); the VM alone owns test TCP :80 and :443.
- Test-only DNS names for Remnawave SNI, WEB, Selfmask, and any fallback hostname. Never point production names at the VM.
- Dedicated test Remnawave Panel/Node and disposable credentials if testing real VLESS/REALITY. Never attach the production Node or production Host.
- Test MTProto credentials and test clients. Do not reuse production secrets.
- Provider console or hypervisor console verified before any disruptive step.
- No production firewall, DNS zone, VPS, API token, Config Profile, Host, or client subscription is used.

The VM must be disposable and independently recoverable. Take a provider snapshot before installing the stack, then a second powered-off or quiesced snapshot after the bootstrap baseline is verified. Record snapshot IDs and confirm that the provider can restore one.

Do not begin if :80/:443 are shared with another service, DNS ownership is ambiguous, console access is unavailable, or a snapshot restore has not been proven.

## 3. Evidence bundle

Create a root-only run directory outside MTProxyL-managed paths, for example `/root/rehearsal/<run-id>/`. Store:
- run metadata and exact repository HEAD / MTProxyL version+commit;
- `settings.conf`, active `haproxy-custom.cfg`, Telemt config, systemd unit/drop-ins, and relevant project `domains.env`, `ports.env`, `services.env` snapshots;
- file owner/group/mode/symlink metadata and SHA-256 for every snapshot;
- `ss -lntup`, systemd state, Docker state (if used), UFW/nftables state, DNS answers, certificate SAN/expiry, and route inventory;
- preflight output, renderer output, complete candidate diff, HAProxy syntax output, traffic-test results, fault-injection results, rollback results, and timestamps.

Redact private keys, API tokens, MTProto secrets, UUIDs, and other credentials before exporting evidence. Keep raw secret-bearing backups on the VM only, mode 0600, and destroy them with the VM after evidence review.

## 4. Rehearsal sequence

### R0 — Baseline and recovery point

1. Install only the pinned dependencies and the exact project revision under test.
2. Establish the intended bootstrap topology with Xray owning public :443 and the temporary HAProxy/SNI bootstrap listener on :24444. Telemt's direct bootstrap listener is :24443.
3. Verify the dedicated Xray loopback inbound at `127.0.0.1:1443` accepts PROXY protocol; verify the public Xray listener does not. Use a test Remnawave Node if testing this path.
4. Verify the real VLESS/REALITY path through bootstrap, FakeTLS/MTProto through bootstrap, direct MTProto compatibility if required, and Selfmask.
5. Save the pre-WEB snapshots **before changing `PROXY_PORT` or enabling WEB**. Verify the bootstrap marker pair is unique and complete.
6. Verify the VM snapshot can be restored, then re-run the baseline checks after restore.

**Gate R0 PASS:** all baseline listeners and test traffic work; recovery point is verified; evidence bundle is complete.

### R1 — Read-only WEB preflight

Run `checks/mtproxyl-web-preflight.py` against the real installed MTProxyL tree and live VM state. It must verify the pinned source blobs, explicit pre-enable settings, DNS/certificate prerequisites, listener ownership, private-port availability, active HAProxy syntax, and systemd binary/config identity.

Record before/after hashes for every input. Confirm that settings, active HAProxy config, Telemt config, firewall, services, and listener ownership did not change.

**Gate R1 PASS:** preflight exits successfully and the before/after state is byte-identical where expected. Any unexpected mutation is an immediate STOP.

### R2 — WEB enable and ACME handoff

This is the first intentionally mutating stage and is permitted only on this VM.

1. Confirm the provider firewall allows inbound TCP/80 and TCP/443, DNS points only to the test VM, and console access is open.
2. Exercise two certificate cases separately:
   - valid certificate already covers all required WEB/Selfmask SANs;
   - controlled missing-WEB-SAN case that forces the pinned upstream ACME path, if the upstream's configured certificate mode permits it.
3. Record the exact commands and prompts used. Do not substitute `nginx-config reset/recreate`.
4. During ACME, observe :80 ownership and whether the upstream temporarily activates its ACME-only HAProxy config. Record whether :24444 is interrupted; do not infer from logs alone.
5. After `web enable`, verify Telemt service health, WEB HTTP listener, WEB TLS receiver, private MTProto listener, Selfmask, and the still-running bootstrap listener. Confirm Xray still owns public :443.
6. Capture post-WEB settings and verify the active custom config has not silently changed. If it changed unexpectedly, stop and restore the snapshot; do not attempt a speculative merge.

**Gate R2 PASS:** WEB is enabled, expected private listeners are present, Xray still owns :443, and any ACME handoff has a documented, repeatable restoration path.

### R3 — Offline renderer and native candidate

1. Run `checks/mtproxyl-offline-render.py` with the pre-WEB settings/config snapshots and post-WEB target settings.
2. Require all pinned source hashes and baseline checks to pass. Review the complete diff, not only the managed block.
3. Verify the final graph:
   - Remnawave SNI precedes WEB SNI;
   - WEB SNI → `mtproxyl_web_tls` → loopback `mtproxyl_web` (`send-proxy` / `accept-proxy ssl`);
   - WEB HTTP backend targets the actual loopback Telemt WEB listener without PROXY;
   - MTProto default/bootstrap backend targets the private Telemt MTProto listener with `send-proxy`;
   - Selfmask/static and HTTP/ACME sections remain present;
   - only the intended public frontend binds :443; private listeners are loopback-only.
4. Confirm renderer creates a new 0600 candidate and does not overwrite active config or reload a service.
5. Run the exact installed HAProxy binary's `-c` check against the candidate. Keep Xray on :443 during this validation.
6. Compare candidate against upstream-generated config and managed-block boundaries. Reject duplicate ACL/backend names, duplicate binds, unowned edits, missing directives, or unexplained deletions.

**Gate R3 PASS:** candidate is independently reviewed, exact-binary syntax-valid, and no active service/config has been changed by the renderer.

### R4 — Private and alternate-port traffic checks

Before public cutover, test private listeners individually and run a test-only HAProxy instance/config on an unused alternate port where feasible. Do not call this official public WEB acceptance: native shared WEB requires the final public :443 endpoint.

Check:
- Telemt WEB HTTP response and expected content;
- WEB TLS receiver certificate/SNI and PROXY negotiation;
- MTProto private listener accepts PROXY and completes a real test-client session;
- Selfmask TLS/static content;
- bootstrap Remnawave and FakeTLS paths still work after backend migration to private `WEB_MTPROXY_PORT + send-proxy`.

**Gate R4 PASS:** application-level checks pass, not merely socket checks.

### R5 — Disposable public :443 cutover

This stage deliberately changes ownership of :443, but only on the isolated VM.

1. Confirm the test Remnawave Node has the dedicated loopback inbound and remains healthy.
2. Record a final snapshot and a machine-readable rollback manifest. Reconfirm console access.
3. Use the supported test-Panel workflow to release the old public Xray :443 inbound. Do not kill `rw-core` or edit generated Xray JSON.
4. Confirm Xray :1443 remains listening and Node health is good.
5. Activate the reviewed candidate through the existing MTProxyL-managed HAProxy service lifecycle. Do not use upstream reset/recreate.
6. Confirm HAProxy alone owns public :443; check all backends and PROXY sender/receiver pairs.
7. Update only the test Host to external port 443 and the test loopback inbound. Never expose :1443.
8. Run real test VLESS/REALITY, browser WEB HTTPS, Telegram MTProto/FakeTLS, Selfmask, and IPv4/IPv6 tests as applicable. Verify client IP behavior at the receiving application.

**Gate R5 PASS:** all intended client protocols work through the public test :443 and unrelated test services remain healthy.

## 5. Fault-injection matrix

Run each case from a known-good snapshot or a separately restored test clone. Record the injected fault, expected detector, observed result, and recovery result. Never combine multiple faults in one run unless explicitly testing compound failure behavior.

| ID | Injected fault | Expected behavior |
|---|---|---|
| FI-01 | Change one pinned MTProxyL source file | Preflight/renderer BLOCK; no active file or service changes |
| FI-02 | Remove WEB SAN / make certificate invalid | Preflight BLOCK or controlled ACME path; no unreviewed candidate apply |
| FI-03 | Block TCP/80 at provider/firewall during forced ACME | WEB enable fails visibly; Xray :443 remains; restore prior HAProxy/bootstrap state |
| FI-04 | Occupy one private WEB/MTProto port | Preflight BLOCK before WEB activation |
| FI-05 | Keep old Telemt :24443 listener alive after WEB transition | Renderer/runtime validation BLOCK; no candidate apply |
| FI-06 | Change active custom config after baseline snapshot | Renderer detects hash drift and BLOCKs |
| FI-07 | Corrupt candidate syntax or remove a required backend | Exact HAProxy `-c` fails; active config/service unchanged |
| FI-08 | Remove `send-proxy` or `accept-proxy` on one leg | Structural gate or real protocol test fails; cutover blocked |
| FI-09 | Reverse Remnawave/WEB SNI precedence | Renderer/inspector BLOCK |
| FI-10 | Make static content backend unavailable | Renderer/runtime acceptance BLOCK |
| FI-11 | Stop Telemt after candidate validation | Runtime/post-check fails; rollback required |
| FI-12 | Fail HAProxy candidate activation | Restore Xray :443 and prior bootstrap config via supported test-Panel/service sequence |
| FI-13 | Interrupt the test Node during inbound transition | Stop; restore test Host/inbound and prior listener ownership |
| FI-14 | Simulate interrupted cutover before Host update | Rollback must restore Xray :443 and prior bootstrap path |
| FI-15 | Simulate rollback command failure | State becomes ROLLBACK_REQUIRED; no false success; operator uses console/snapshot recovery |

Fault injection must not be performed against production, a shared host, or a VM containing valuable data.

## 6. Rollback rehearsal

Rollback is a separate acceptance, not a cleanup assumption.

1. Stop/release HAProxy public :443 using the supported service path.
2. Restore the pre-cutover custom HAProxy config from the verified root-only backup; validate it before activation. Preserve the original bootstrap route.
3. Restore MTProxyL's pre-WEB settings and use the pinned supported WEB disable/lifecycle path to return Telemt to its original direct bootstrap listener. Verify exact listener owner and port.
4. Restore the original bootstrap backend and PROXY flags so they match the restored Telemt listener. Do not leave `send-proxy` enabled against a listener that does not accept it.
5. Restore the test Remnawave Host and public Xray :443 inbound through the supported Panel workflow, only after HAProxy releases :443. Keep the loopback inbound only if the test plan requires it.
6. Restore only firewall rules created by this rehearsal. Do not flush nftables/UFW or overwrite unrelated rules.
7. Verify Xray owns :443 again, bootstrap :24444 works, Telemt direct :24443 works, Selfmask/Panel/Node are healthy, and real VLESS/REALITY + MTProto test sessions pass.
8. Compare all restored file hashes, owners, modes, unit definitions, firewall deltas, and listener ownership against R0. Document intentional differences; unexplained differences fail rollback.
9. Restore the provider snapshot and repeat a short baseline smoke test to prove snapshot recovery is also viable.

**Gate ROLLBACK PASS:** the R0 service graph and client behavior are restored, evidence matches the recovery manifest, and snapshot recovery has been demonstrated.

## 7. Stop conditions

Stop immediately, preserve logs, and do not continue to the next gate if:
- any production DNS, Host, Node, API token, VPS, or secret is detected;
- out-of-band console or verified recovery snapshot is unavailable;
- public :443 is owned by an unexpected process;
- preflight mutates any file/service/firewall state;
- WEB activation changes an unowned custom-config section;
- candidate contains unexplained upstream/managed-block differences;
- HAProxy syntax, PROXY negotiation, or a real client protocol test fails;
- rollback cannot restore the original listener ownership and test traffic.

A failed gate is recorded as BLOCKED/FAILED, not silently retried with relaxed assertions.

## 8. Required result record

For each run, append a dated record to the acceptance plan with:
- VM/provider/image and OS/kernel details (no credentials);
- exact repository commit and upstream MTProxyL commit;
- snapshot IDs and recovery proof;
- R0–R5 and ROLLBACK gate results;
- each FI case result;
- exact commands/exit codes and relevant redacted log references;
- before/after config hashes and listener owners;
- protocol-level results for IPv4 and IPv6;
- unresolved defects and explicit next action.

Do not change this document's status to PASS until the complete run and rollback have actually been performed.
