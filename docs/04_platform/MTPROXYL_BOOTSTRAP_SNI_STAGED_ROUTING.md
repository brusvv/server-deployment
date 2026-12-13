# MTProxyL bootstrap SNI routing (staged)

**Branch:** `feature/mtproxyl-runtime-inspector`  
**Purpose:** Validate Remnawave SNI passthrough through the existing MTProxyL-managed HAProxy without taking public TCP/443 away from Xray and without enabling the upstream WEB Proxy mode.

## 1. Runtime baseline observed on the VPS

**Observed 2026-12-09 after the pinned MTProxyL 1.8.21 installer returned exit code 1 and the Telemt engine was started manually:**

| Component | Current state |
|---|---|
| Telemt binary | 3.5.17 installed |
| Telemt systemd unit | `logwatchd.service`, enabled and active |
| Telemt listener | `0.0.0.0:24443` |
| MTProxyL HAProxy | 3.2.25, active |
| MTProxyL HAProxy listeners | public TCP/80; loopback TCP/8444 |
| MTProxyL custom config | disabled (`NGINX_CUSTOM_ENABLED=false`) at the time of inspection |
| MTProxyL WEB Proxy | disabled (`WEB_ENABLED=false`) after WEB preflight rejected the 24443 bootstrap port |
| Xray public listener | `*:443`, still owned by `rw-core` |
| Xray dedicated inbound | `127.0.0.1:1443`, still owned by `rw-core` |
| UFW | TCP/80 and TCP/443 public; a source-restricted test rule was later added for TCP/24443 |

The active generated HAProxy config passed `haproxy -c`. It contained only the HTTP/ACME frontend on :80, the loopback Selfmask frontend on :8444, and the site/static backends. It did not contain a public SNI frontend or an Xray backend.

Telemt initialization may initially report ME writer failures and use Direct fallback while it initializes. The subsequent Telemt API snapshot showed `me.status=ready`, `route_mode=middle`, `reroute_active=false`, and 43/43 active writers. This is treated as normal startup behavior for this deployment, not as a reason to reinstall MTProxyL.

## 2. Why the existing WEB HAProxy stage is not used yet

The existing `modules/05-haproxy.sh` / `checks/mtproxyl-readiness.py` path is specifically for MTProxyL's **WEB + Selfmask shared layout**. It requires all of the following:

- `WEB_ENABLED=true`;
- `WEB_LAYOUT=shared`;
- the generated public frontend `mtproxyl_public`;
- WEB TLS and HTTP backends;
- the corresponding PROXY-protocol receiver/sender.

The pinned MTProxyL 1.8.21 installer rejected WEB when its public proxy port was 24443 because the WEB client path is tied to public TCP/443. Do not rerun that failed WEB wizard and do not try to bypass its WEB port preflight.

The current runtime is a different valid intermediate layout: Telemt directly owns :24443, while MTProxyL HAProxy owns :80 and loopback :8444. A separate bootstrap-only SNI frontend is required.

## 3. Bootstrap topology

The new optional stage `haproxy-bootstrap` adds a temporary, independent HAProxy listener on TCP/24444:

```text
External test client
        |
        | TCP/24444
        v
MTProxyL-managed HAProxy
frontend sd_bootstrap_sni
        |
        +-- SNI in REMNAWAVE_SNI_DOMAINS
        |       |
        |       v
        |   127.0.0.1:1443
        |   Xray dedicated VLESS/REALITY inbound
        |   HAProxy sends PROXY v1
        |
        +-- all other SNI / non-SNI TCP
                |
                v
            127.0.0.1:24443
            existing Telemt listener
```

The direct Telemt listener on :24443 is not moved or stopped. Existing Selfmask listeners on :80/:8444 are not changed. Public Xray on :443 remains untouched. The temporary SNI port is intentionally distinct from :80, :443, :1443, :24443 and :8444.

This stage is for a controlled end-to-end bootstrap test. It does not activate the public :443 cutover and does not enable WEB Proxy.

## 4. Required prerequisites

### 4.1 Verify the dedicated Xray inbound

In Remnawave Panel, open **Config Profiles**, select the profile actually assigned to this local Node, and read back the dedicated inbound bound to `127.0.0.1:1443`.

Confirm all of these before enabling PROXY protocol in the Server Deployment config:

- the inbound is enabled on the local Node;
- `listen` is `127.0.0.1` and `port` is `1443`;
- `streamSettings.sockopt.acceptProxyProtocol` is `true`;
- the Node is Online and the listener is still present after the applied profile.

Do not enable PROXY protocol on the existing public :443 inbound. HAProxy's `send-proxy` is only configured on the Xray backend; the Telemt backend receives an unchanged TCP stream without a PROXY header.

After the above facts are read back, leave the two lifecycle flags at their safe default `0`:

```ini
XRAY_SEND_PROXY="0"
XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="0"
```

Do not edit them manually. The combined SNI-bootstrap manager asks for a typed `READY` attestation, creates a backup of `config/services.env`, sets both flags to `1`, runs the read-only HAProxy preflight, applies the marked block and verifies the listener. If the operation fails, the original flag values are restored. The manager does not read or modify the Remnawave Config Profile; the typed confirmation remains an operator assertion.

### 4.2 Enable MTProxyL custom frontend config

The unified **MTProxyL + HAProxy ingress** profile stage performs this step automatically through the supported MTProxyL CLI after the pinned MTProxyL installer has completed:

```bash
/opt/mtproxyl/mtproxyl.sh selfmask nginx-config on
```

MTProxyL asks for confirmation before it stops rebuilding the generated config. The stage verifies the read-only status JSON and proceeds only when `nginx_custom_enabled=true`, `nginx_custom_active=true` and `front=haproxy`. It never edits `settings.conf` directly and never writes a replacement base config itself.

Do not edit the generated file under `/opt/mtproxyl-haproxy/conf/` directly. Keep `WEB_ENABLED=false` throughout this bootstrap phase.

### 4.3 Confirm runtime prerequisites

The stage checks these live facts before producing a candidate:

- MTProxyL `FRONT_SERVER=haproxy`;
- `NGINX_CUSTOM_ENABLED=true`, `SELFMASK_ENABLED=true`, `WEB_ENABLED=false`;
- the custom HAProxy config is the one referenced by `mtproxyl-haproxy.service`;
- Telemt is listening on the saved `PROXY_PORT` and is reachable through IPv4 loopback/wildcard;
- Xray is listening on `127.0.0.1:1443` (required only when enabling SNI bootstrap, not for the MTProxyL installation itself);
- Xray still owns public :443;
- temporary TCP/24444 is free;
- the Remnawave SNI allowlist is non-empty and does not collide with Selfmask or the configured WEB name.

The current service defaults are in `config/services.env`:

- `HAPROXY_SNI_BOOTSTRAP_PORT=24444`;
- `MTPROXYL_DIRECT_BACKEND_HOST=127.0.0.1`;
- `MTPROXYL_LISTENER_PROCESS_HINT=logwatchd`.

Change the process hint only if the actual Telemt process name shown by `ss -lntp` is different.

## 5. Run the staged check and apply

First run the read-only check:

```bash
cd /opt/server-deployment
sudo ./install.sh --check --stage haproxy-bootstrap
```

It validates the prerequisites, builds a temporary candidate, and runs the installed MTProxyL HAProxy binary's syntax check. It does not write the active config, reload a service, or change the firewall.

Only after the check passes, run the interactive stage:

```bash
sudo ./install.sh --run --stage haproxy-bootstrap
```

The combined profile stage installs MTProxyL in MTProto-only mode with `WEB_ENABLED=false` and enables its custom HAProxy config through the native CLI. If the dedicated Xray loopback inbound is not yet listening on `127.0.0.1:1443`, the stage leaves SNI bootstrap OFF and reports the Remnawave preparation needed; it does not roll back the successful MTProxyL/Telemt installation. After the Node has loaded the dedicated inbound, resume SNI activation through the Network Services manager, which invokes `haproxy_bootstrap_manager.py enable`. The manager asks for typed `READY`, backs up and enables the PROXY flags, runs the read-only stage check, and applies only the marked listener on TCP/24444. Its apply stage creates a restricted HAProxy config backup and verifies the bootstrap listener plus the existing Xray and Telemt listeners. On failure it restores the previous config and the original flag values.

**The stage does not modify UFW or nftables.** After the listener is confirmed on TCP/24444, add a source-restricted UFW rule for the test client only:

```bash
sudo ufw allow from CLIENT_PUBLIC_IPV4 to any port 24444 proto tcp \
  comment 'Server Deployment SNI bootstrap test'
```

Do not open 24444 to `Anywhere` during the bootstrap test.

## 6. End-to-end tests

Use temporary client profiles/Hosts; do not replace the production Host or the existing direct MTProxy link.

1. **VLESS/REALITY test:** use a temporary Remnawave Host pointing to the same server on port 24444 and the dedicated inbound on :1443. Its SNI must be one of `REMNAWAVE_SNI_DOMAINS`. Confirm a real application request succeeds. A TCP connect or PROXY preamble smoke test alone is not a PASS.
2. **Telemt fallback test:** create a temporary Telegram proxy link using the existing Telemt secret but port 24444 and the configured FakeTLS hostname. Because that SNI is outside the Remnawave allowlist, HAProxy must forward the unchanged stream to Telemt on :24443.
3. **Regression:** verify the original direct MTProxy endpoint on :24443 still works, Selfmask on :80/:8444 still responds, and the original Xray listener on :443 remains available.
4. Record timestamped, redacted output and mark transport/client-IP criteria according to `PROXY_PROTOCOL_END_TO_END_ACCEPTANCE.md`.

## 7. Rollback

The stage creates a backup beside `/opt/mtproxyl/haproxy-custom.cfg` before applying. To remove only the bootstrap route, restore that backup to the active custom-config path and reload `mtproxyl-haproxy.service` after validating the restored file with `haproxy -c`.

Do not disable custom-config mode as a rollback shortcut: MTProxyL would switch back to its generated file and discard the active Server Deployment routing block. Keep the backup until both the bootstrap route and its rollback have been verified.

## 8. Final public :443 cutover remains separate

This bootstrap stage does not authorize cutover. The final public bind must remain blocked until:

- actual VLESS/REALITY traffic passes through HAProxy to Xray;
- actual Telegram FakeTLS traffic passes through HAProxy to Telemt;
- PROXY preamble acceptance is verified at the dedicated Xray inbound;
- the intended REALITY fallback and client-IP preservation are tested;
- backup and rollback are available for a maintenance window.

Only then should a separate cutover plan enable MTProxyL WEB/shared mode and release the current Xray :443 listener before moving the HAProxy frontend to :443. The current combined profile stage intentionally does not enable WEB and does not perform this cutover: pinned MTProxyL 1.8.21 WEB requires public TCP/443, while Xray owns it during bootstrap.
