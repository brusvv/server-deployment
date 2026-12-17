# PROXY protocol: end-to-end acceptance checklist

**Branch:** `feature/mtproxyl-runtime-inspector`  
**Scope:** Remnawave local Node → MTProxyL-managed HAProxy → Xray loopback inbound → REALITY fallback → Nginx → upstream application.  
**Mode:** staged validation only. This checklist does not authorize a public :443 cutover.

## 1. What must be proven

There are two different acceptance results:

1. **Transport acceptance:** HAProxy sends a valid PROXY preamble to the dedicated Xray loopback inbound, and Xray accepts it before the VLESS/REALITY stream.
2. **Client-IP preservation:** the original client address remains available through the REALITY fallback, Nginx and the relevant upstream headers/logs.

A successful HAProxy syntax check, an open TCP port, or a Node Online status is not sufficient evidence for either end-to-end result.

## 2. Acceptance matrix

Record each row as PASS / PARTIAL / INCONCLUSIVE / FAIL / BLOCKED and attach timestamped, redacted evidence. Use PARTIAL when only a sub-check passed, and INCONCLUSIVE when a diagnostic cannot prove the acceptance criterion. Never paste UUIDs, REALITY private keys, passwords, tokens, or full client links into the report.

| ID | Layer / test | Where to click or run | PASS criteria | Failure meaning / next action |
|---|---|---|---|---|
| P0 | Baseline and rollback | VPS provider console: create snapshot; then SSH read-only checks in §4 | Snapshot exists; current public :443 owner and firewall state recorded; Panel/Node reachable | Stop before changes if no recovery path |
| P1 | Dedicated Xray inbound exists | Remnawave Panel → **Config Profiles** → active profile on this VPS → edit JSON; inspect `inbounds[]` | Unique tag (e.g. `Steal-Haproxy`), `listen: 127.0.0.1`, `port: 1443`, VLESS/TCP/REALITY values intentionally match the working inbound, `sockopt.acceptProxyProtocol: true` | Do not enable PROXY on the existing public :443 inbound |
| P2 | Inbound enabled on Node | Panel → **Nodes** → local Node → **Core Configuration** | `Steal-Haproxy` is enabled; existing public inbound remains enabled during bootstrap | Save/redeploy Node configuration, then re-check runtime |
| P3 | User access / squads | Panel → **Internal Squads** (or relevant squad editor) → same user groups as current inbound | Test user is authorized for the new inbound; no accidental user/squad exposure | Fix squad assignment before traffic testing |
| P4 | Runtime listeners | SSH: `ss`, Docker container/process checks in §4; also inspect Node status in Panel | `*:443` remains owned by current Xray during bootstrap; `127.0.0.1:1443` is listening; `remnanode` container is running and `rw-core` is present; Panel reports Node Online | Profile JSON and a running container alone do not prove Xray is running; correlate container, process, listener and Panel state |
| P5 | Direct PROXY preamble smoke test | SSH, command in §5; inspect `remnanode` logs | TCP connect succeeds, the PROXY v1 preamble is sent, and logs show no parse error; a silent socket/no immediate reply is only preliminary evidence and is not a full PASS | The probe does not send VLESS/REALITY data and cannot prove Xray parsed/retained the address; P8 is the decisive transport test |
| P6 | HAProxy backend directive | MTProxyL custom config at `/opt/mtproxyl/haproxy-custom.cfg`; inspect backend `remnawave_xray` | Only the Remnawave Xray backend uses `send-proxy` or `send-proxy-v2`; unrelated backends unchanged | Correct config through project HAProxy stage; don't hand-edit active config without backup |
| P7 | PARTIAL | 2026-12-09; 12:32–12:43 CET | After the pinned installer exited 1, `mtproxyl start` successfully created and started `logwatchd.service` (Telemt 3.5.17); `ss` confirmed `0.0.0.0:24443`. MTProxyL HAProxy 3.2.25 is active; generated config syntax passed and currently contains only :80 HTTP and loopback :8444 Selfmask frontends plus static/site backends. Settings show `WEB_ENABLED=false` and `NGINX_CUSTOM_ENABLED=false`. Xray remains on public :443 and loopback :1443. A source-restricted UFW rule was subsequently added for the direct :24443 test. | MTProto engine is running, but the shared-WEB HAProxy route is not installed. Do not run the existing `--stage haproxy` against this WEB-disabled layout. Enable MTProxyL custom config, verify `acceptProxyProtocol=true` on the dedicated Xray inbound, then use the separate `haproxy-bootstrap` stage on :24444. No public :443 cutover is authorized. |
| P8 | Actual VLESS/REALITY through HAProxy | Client app: select test subscription/profile whose Host maps to `Steal-Haproxy`; connect through bootstrap port 24443 | Real application traffic succeeds via HAProxy; Xray/Node logs show no PROXY preamble or handshake errors | Check Host external port, inbound/squad, send-proxy mode, listener and REALITY parity |
| P9 | REALITY fallback → Nginx PROXY | VPS: controlled request to the WEB/SNI fallback and inspect Nginx/application logs | Nginx sees the expected client address in `$proxy_protocol_addr`; expected upstream receives it in the intended header | `xver=1` is downstream from Xray; inspect fallback target and vhost headers separately |
| P10 | IPv4 preservation | Run P8/P9 from a known IPv4 client; correlate source address in client-side test record and upstream log | Exact client IPv4 is visible at the intended observation point | Investigate PROXY format, fallback and Nginx header mapping |
| P11 | IPv6 preservation | Repeat P8/P9 from a known IPv6 client, only if IPv6 ingress is enabled and routed | Exact client IPv6 is visible; no `0.0.0.0:0` or address-family corruption | Treat IPv6 as a separate blocker; do not infer it from IPv4 success |
| P12 | Negative / safety test | During controlled maintenance window, connect to the PROXY-enabled loopback inbound without a PROXY header; do not test against public inbound | The connection is rejected/closed as expected; public direct inbound remains usable during bootstrap | Confirms the dedicated listener requires PROXY; avoid exposing this port publicly |
| P13 | Post-Node-redeploy regression | After any Server Guard profile apply and Node redeploy, repeat P4, P8, P9 | Both listeners and real client traffic still pass; routing policy changes did not break ingress | Roll back profile/Node change if listener or traffic regresses |
| P14 | Final cutover gate | Only after P0–P13 required rows pass: maintenance window; release Xray :443; run HAProxy stage targeting :443; update public Host | HAProxy owns public :443; Host external port is 443 while selected inbound is loopback :1443; all SNI routes pass | Keep bootstrap port available and execute documented rollback; never force-bind over Xray |

**Important:** P5 is only a low-level smoke test. Xray may wait for the next VLESS/REALITY bytes after parsing the PROXY preamble, so a silent socket or timeout is not by itself a definitive PASS/FAIL. P8 is the decisive transport test.

## 3. Remnawave Panel: exact click path

Perform this during G1/G2, while the current public inbound remains unchanged.

1. Open the local Remnawave Panel in the browser.
2. Open **Config Profiles**.
3. Select the profile actually assigned to the local Node on this VPS. Do not choose by name alone; confirm the Node assignment.
4. Open the profile editor / JSON configuration.
5. Duplicate the working VLESS/TCP/REALITY inbound as a starting point, but give it a unique tag such as `Steal-Haproxy`.
6. Change only the new inbound's listener fields to:
   - `listen: "127.0.0.1"`
   - `port: 1443`
7. On this new inbound only, add:
   - `streamSettings.sockopt.acceptProxyProtocol: true`
8. Preserve the intended VLESS/REALITY parameters, including the existing fallback target and `xver: 1`, unless a separately reviewed design change requires otherwise.
9. Save the Config Profile.
10. Open **Nodes** → select the local Node → **Core Configuration**. Enable the new `Steal-Haproxy` inbound. Keep the old public :443 inbound enabled during bootstrap.
11. Open **Internal Squads** (or the squad assignment interface used by this deployment). Authorize the same test users/squads for the new inbound.
12. Apply/redeploy the Node configuration using the Panel's normal Node action.
13. Wait for the Node to return **Online**. Then verify the actual listeners over SSH using §4.

Do not add a public Host pointing directly to port 1443. During bootstrap, the public client endpoint remains HAProxy's temporary port (normally 24443). At final cutover, the public Host must select `Steal-Haproxy` but explicitly publish external port 443.

UI labels can differ slightly between Remnawave versions. If a menu is not present, stop and confirm the installed Panel version rather than guessing at a different control.

## 4. Read-only VPS checks

Run over SSH. These commands inspect state; they do not change listeners, firewall rules, or services.

```bash
# Listener ownership and relevant ports
sudo ss -lntp | grep -E ':(80|443|1443|24443)\b' || true

# RemnaNode is a Docker container in this eGamesAPI deployment.
# Do not use `systemctl is-active remnanode` as the Node health check.
sudo docker ps -a --filter name=remnanode \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
sudo docker inspect -f '{{.Name}} status={{.State.Status}} network_mode={{.HostConfig.NetworkMode}}' remnanode
sudo docker top remnanode -eo pid,comm | grep -E 'rw-core|rw-node|s6' || true

# HAProxy unit state (only if this deployment uses this systemd unit).
# `inactive` is not enough to conclude HAProxy is absent; inspect installed units/containers.
sudo systemctl is-active mtproxyl-haproxy.service 2>/dev/null || true
sudo systemctl list-unit-files 'mtproxyl*' --no-legend 2>/dev/null || true

# HAProxy configuration syntax (only if the binary and config exist).
if sudo test -x /opt/mtproxyl-haproxy/sbin/haproxy && sudo test -f /opt/mtproxyl/haproxy-custom.cfg; then
  sudo /opt/mtproxyl-haproxy/sbin/haproxy -c -q -f /opt/mtproxyl/haproxy-custom.cfg
else
  echo 'HAProxy binary/config not found at the expected MTProxyL paths'
fi

# Inspect only relevant config lines (only if the config exists).
if sudo test -f /opt/mtproxyl/haproxy-custom.cfg; then
  sudo grep -nE 'backend remnawave_xray|server .*127\.0\.0\.1:1443|send-proxy' /opt/mtproxyl/haproxy-custom.cfg
fi

# Recent Node container logs and HAProxy unit logs.
sudo docker logs --since 30m remnanode 2>&1 \
  | grep -Ei 'XrayController|XrayService|s6|error|warn|failed' \
  | tail -n 120
sudo journalctl -u mtproxyl-haproxy.service -n 120 --no-pager
```

Expected bootstrap listener state:

| Socket | Expected owner |
|---|---|
| `*:443` | Existing Xray / rw-core |
| `127.0.0.1:1443` | New Xray inbound |
| `*:24443` (or configured bootstrap bind) | MTProxyL-managed HAProxy |

In this eGamesAPI layout, `remnanode` is a Docker container with `network_mode: host`; `systemctl is-active remnanode` may therefore print `inactive` even while the container and its processes are healthy. Use `docker inspect`, `docker top`, `ss`, and Panel Node status together. Do not treat `inactive` as a Node failure without checking the container. Do not assume the MTProxyL HAProxy unit exists; verify the installed unit/container and paths first. Do not run restart/reload commands as part of this read-only section.

## 5. PROXY v1 smoke probe (diagnostic only)

This sends a harmless PROXY v1 preamble to the loopback listener and then closes. It does not authenticate as a VLESS client and cannot replace P8.

```bash
python3 - <<'PY'
import socket, time

target = ("127.0.0.1", 1443)
payload = b"PROXY TCP4 198.51.100.10 203.0.113.20 45678 1443\r\n"

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(3)
try:
    s.connect(target)
    s.sendall(payload)
    time.sleep(0.5)
    print("TCP connected; PROXY v1 preamble sent.")
    try:
        data = s.recv(64)
        print("Backend replied:", repr(data))
    except socket.timeout:
        print("No immediate reply (not a failure by itself; Xray may await VLESS/REALITY bytes).")
except OSError as e:
    print("Socket/protocol probe failed:", repr(e))
finally:
    s.close()
PY
```

The example uses documentation-only IP ranges (198.51.100.10 and 203.0.113.20); they are not real client addresses. Do not interpret an open TCP connection as proof that the parsed address reached Nginx.

## 6. How to prove client-IP preservation

Use a controlled client with a known public source IP and a test endpoint/log that you administer.

1. Record the client's public IPv4 (and IPv6 separately, if testing IPv6).
2. Connect through the HAProxy bootstrap endpoint using the actual VLESS/REALITY client configuration.
3. Trigger a request that follows the intended REALITY fallback to Nginx.
4. At Nginx, inspect the value of `$proxy_protocol_addr`. This is the address parsed from the PROXY preamble.
5. Inspect the actual upstream request headers or application access log. Confirm which header is expected to carry the client address (`X-Real-IP`, `X-Forwarded-For`, or an application-specific field).
6. Compare the observed address with the controlled client's public address.
7. Repeat independently over IPv4 and IPv6.

Do not use a generic "what is my IP" request as the only proof: it may take a different route and never traverse the REALITY fallback being tested.

Current runtime notes in [REMNAWAVE_RUNTIME_AND_RECOVERY.md](../04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md):
- Nginx socket listeners use `proxy_protocol`.
- REALITY `xver=1` is the Xray → Nginx leg, not HAProxy → Xray.
- `the subscription vhost` explicitly forwards `$proxy_protocol_addr`; the captured `the Panel vhost` config uses `$remote_addr` and does not establish that the original address is preserved.
- Do not add global `set_real_ip_from unix:` without reviewing the trust boundary; the socket permissions and all local UNIX socket peers matter.

## 7. Result sheet

Copy this table into the change/acceptance report and fill it with actual results. Do not mark tests PASS based only on config inspection.

| ID | Result | Date/time (UTC) | Evidence (redacted log / screenshot / command output) | Notes |
|---|---|---|---|---|
| P0 | BLOCKED | | | |
| P1 | PARTIAL | 2026-12-09; time/zone not recorded | The new `Steal-Haproxy` listener is running at `127.0.0.1:1443` after the supplied profile update | Runtime bind is confirmed; the saved Config Profile has not been read back in this run to independently verify `sockopt.acceptProxyProtocol: true`. |
| P2 | PASS | 2026-12-09; time/zone not recorded | `rw-core` listens on both `*:443` and `127.0.0.1:1443` | The new inbound is present in the effective Xray runtime. Panel Node Online status still needs a separate check for full P4. |
| P3 | BLOCKED | | | |
| P4 | PARTIAL | 2026-12-09; time/zone not recorded | `ss` shows `rw-core` on `*:443` and `127.0.0.1:1443` (same PID 1769798); `docker inspect` reports `/remnanode status=running network_mode=host`; `docker top` shows `rw-node` and `rw-core` | Runtime container and process state confirmed. Panel's explicit Node Online status has not been separately captured, so keep P4 PARTIAL. |
| P5 | INCONCLUSIVE | 2026-12-09; time/zone not recorded | `TCP connected; PROXY v1 preamble sent.` / `No immediate reply; Xray may be waiting for VLESS/REALITY data.` | Consistent with the expected waiting behavior, but no real VLESS/REALITY handshake or log-based parse confirmation. P8 remains required. |
| P6 | BLOCKED | | | |
| P7 | PARTIAL | 2026-12-09; 12:32–12:43 CET | Telemt 3.5.17 binary and `logwatchd.service` are installed/running; `0.0.0.0:24443` listener confirmed. MTProxyL HAProxy 3.2.25 active; generated config syntax PASS, current binds :80 and 127.0.0.1:8444. `WEB_ENABLED=false`, `NGINX_CUSTOM_ENABLED=false`; `*:443` and `127.0.0.1:1443` remain owned by `rw-core`. Source-restricted UFW rule added for direct test on :24443. | MTProxyL/Telemt is partially installed and the direct MTProto engine is running. SNI mux is not yet active. Enable custom config and verify the dedicated Xray inbound's PROXY protocol setting before running `sudo ./install.sh --check --stage haproxy-bootstrap`; do not use the WEB-shared `haproxy` stage or release public :443. |
| P8 | BLOCKED | | | |
| P9 | BLOCKED | | | |
| P10 | BLOCKED | | | |
| P11 | BLOCKED / N/A | | | |
| P12 | BLOCKED | | | |
| P13 | BLOCKED | | | |
| P14 | BLOCKED | | | |

### Latest observed run (2026-12-09)

The operator reported the following after applying the second inbound:

- `ss` showed `rw-core` listening on both `*:443` and `127.0.0.1:1443` (same process PID in the captured output). This confirms the two runtime listeners are present; it does not by itself confirm Panel Node Online or end-to-end client traffic.
- The local smoke probe connected to `127.0.0.1:1443` and sent a syntactically valid PROXY v1 preamble. It received no immediate reply. This is **INCONCLUSIVE**, not a full PASS: the probe did not send VLESS/REALITY bytes and did not verify the parsed source address.
- `remnanode` is `Up 35 hours`; `docker inspect` reports `status=running network_mode=host`; `docker top` shows `rw-node` and `rw-core`. The earlier `systemctl is-active remnanode → inactive` is expected for this Docker-managed Node and is not a failure signal.
- No `mtproxyl*` systemd unit files or matching Docker containers were found. `/opt/mtproxyl`, `/opt/mtproxyl-haproxy`, the expected HAProxy binary and `/opt/mtproxyl/haproxy-custom.cfg` are missing. Together with no `24443` listener, this confirms MTProxyL/HAProxy is not installed in this VPS layout.

No public port cutover or MTProxyL/HAProxy activation is authorized by these observations. Keep Xray on public `443`.
### P7 / G3 pre-install guard

#### Pinned wrapper CI result (2026-12-09)

GitHub Actions run [48281040681](https://github.com/brusvv/server-deployment/actions/runs/48281040681) completed successfully for branch HEAD commit `7628244bf457454d7dbf5642dadb7d6d8a96a85a`: Fast/static regressions and Integration/filesystem regressions both passed.

The run includes `tests/mtproxyl-pinned-wrapper.sh`, `tests/mtproxyl-installer-guard.sh` and `tests/mtproxyl-tty-handoff.py`. Both CI jobs ended with `success`. The new wrapper test uses mocked DNS/socket/process checks and a disposable Git fixture. It verifies pinned-file integrity, SNI collision rejection, free-port requirements and read-only `--check`; it does **not** run the MTProxyL installer or modify firewall/services.

CI validates the repo wrapper, not the target VPS runtime. The VPS read-only wrapper preflight is PASS, but the subsequent installer hand-off only partially completed and exited 1. P7 is PARTIAL until the runtime listeners, active config and actual bootstrap frontend are verified.
### Pinned wrapper and failed installer hand-off

The repository contains `vendor/mtproxyl/1.8.21/install.sh` and `scripts/mtproxyl-1.8.21-pinned-wrapper.sh`. The VPS read-only check completed successfully, after which the operator ran the confirmed `mtproxyl` stage.

The installer hand-off is a real third-party installation action, not a dry-run. It ran with pinned upstream commit `10b789b29a079be295a3bf850660832716a8bb83` and exited with code 1 after the WEB preflight rejected the selected public port. The attempt did make persistent changes: Telemt binary, MTProxyL HAProxy, certificate and renewal hook were installed; UFW allowed TCP/80 and TCP/443. It did not start the proxy engine; the Selfmask check also reported that a PQ-capable OpenSSL binary was not available.

**Root cause in pinned MTProxyL 1.8.21:** with the selected `--front haproxy`, `--proxy-mode combined`, `--port 24443` and `--web-layout shared`, the stock code calculates the public WEB port from `PROXY_PORT` and then rejects any public WEB port other than 443. The client WEB endpoint is on TCP/443. `--front haproxy` selects the embedded Selfmask frontend; it is not the same setting as `--web-frontend haproxy`, which is a separate external-WEB-frontend mode and has different validation constraints. Do not repeat the same wrapper hand-off or bypass the WEB preflight.

The current runtime must be inspected before further action. In particular:
- do not assume that an active Selfmask HAProxy service is already listening on the bootstrap TCP/24443;
- do not assume the Telemt engine is running merely because its binary and systemd autostart unit were installed;
- do not run `mtproxyl start` until the current bind addresses, ports, PROXY settings and active HAProxy config are read back;
- do not add a public UFW rule for 24443 until a listener is confirmed and a source-restricted test rule is approved;
- keep the existing Xray listener on public TCP/443. No public cutover is authorized.

The bootstrap design must be revised so that the HAProxy public frontend can accept the temporary test port, route Remnawave SNI to Xray loopback, and route the MTProxy fallback to a loopback Telemt listener without taking TCP/443 from Xray. WEB must remain on its supported public TCP/443 endpoint; enabling WEB on 24443 is not a supported shortcut.

### VPS read-only preflight result (2026-12-09)

**Wrapper preflight: PASS.** The operator ran `sudo bash scripts/mtproxyl-1.8.21-pinned-wrapper.sh --check`. The output confirmed:

- pinned upstream version 1.8.21 and commit integrity;
- bootstrap TCP port 24443 as the configured temporary port;
- expected Xray listeners on public TCP/443 and loopback 127.0.0.1:1443;
- WEB and Selfmask DNS checks and SNI separation passed;
- UFW is active, with an explicit warning that the pinned Selfmask Let's Encrypt path adds ALLOW rules for TCP/80 and TCP/443;
- the wrapper itself did not run the installer, change UFW, or modify services; TCP/24443 remains blocked pending a separate operator-approved firewall rule.

No actual domain names, public IP addresses, credentials, or private configuration values are recorded here. This preflight is not an MTProxyL installation and does not satisfy P7. The next gate is a separately reviewed, explicitly confirmed installer hand-off. Keep Xray on public TCP/443 until real VLESS/REALITY traffic through the bootstrap endpoint passes; do not perform the final cutover on the strength of preflight output alone.

### Actual installer attempt (2026-12-09, about 10:55 UTC)

The operator's terminal output confirms a **partial install with exit code 1**, not a successful MTProxyL deployment:

- Telemt 3.5.17 binary was downloaded and its SHA-256 verified; the binary engine and `logwatchd.service` autostart unit were installed.
- MTProxyL-managed HAProxy 3.2.25/OpenSSL 3.5.7 was installed. The Selfmask checker reported the service active, its config present, and the local placeholder returning HTTP 200.
- Let's Encrypt certificate issuance succeeded; the renewal hook was installed. The upstream installer reported that UFW opened TCP/80 and TCP/443.
- The Selfmask check also reported no available PQ-capable OpenSSL binary. This is a separate check from the OpenSSL version bundled with the HAProxy binary.
- The installer explicitly reported that the proxy was not started. Its external request to the bootstrap endpoint on TCP/24443 failed with HTTP 000.
- WEB setup then failed its own preflight: the computed public WEB port was 24443, but the pinned WEB implementation expects the client-facing public port to be 443. The installer exited 1.

No user domains, public IP addresses, secrets or full config values are recorded here. UFW TCP/24443 was not reported as opened by this installer. The active listener ownership and persisted MTProxyL settings still require a read-only VPS inspection. Until then, P7 remains PARTIAL, P8–P14 remain BLOCKED, and the public Xray :443 must remain untouched.


## 8. Stop conditions

Stop and do not proceed to public :443 cutover if any of these applies:

- `127.0.0.1:1443` is absent from the actual listener list.
- The PROXY-enabled inbound is exposed on a public interface.
- HAProxy sends PROXY to an Xray inbound that does not accept it, or sends no PROXY header to an inbound that requires it.
- Actual VLESS/REALITY traffic through bootstrap fails.
- IPv4/IPv6 client-IP behavior is unknown but required by the deployment.
- The only evidence is `haproxy -c`, a listening socket, or Node Online.
- A Node redeploy after Server Guard changes the inbound or breaks traffic.

Keep bootstrap :24443 until final :443 acceptance and rollback are complete.


## 9. CI wire-level regression: HAProxy sender only

The integration suite now runs the repository test `tests/haproxy-proxy-protocol-wire.py`
against the HAProxy package installed on the Ubuntu CI runner. The package is
not version-pinned. The test starts an isolated HAProxy process with three
loopback frontends and temporary backends:

- `send-proxy`: a strict fixture receiver parses PROXY v1 and checks the
  original client source address/port and HAProxy frontend destination tuple;
- `send-proxy-v2`: a strict fixture receiver parses the binary v2 preamble
  and checks the same tuple;
- no PROXY option: the fixture receives the application payload unchanged,
  without a preamble.

The test verifies a request/response round trip through each frontend and
cleans up the temporary HAProxy process and sockets. It does not read or write
the active MTProxyL configuration and does not touch any VPS.

**Evidence boundary:** this regression proves that the tested HAProxy binary
emits the expected v1/v2 wire format and that an independent strict fixture
can parse it. It does **not** prove that the selected Xray build accepts either
format, that MTProxyL's selected engine accepts PROXY, that the production
WEB TLS listener handles the preamble correctly, or that VLESS/REALITY client
traffic succeeds. Those remain separate runtime gates: P1–P4 for the actual
Xray receiver configuration/listener, P8 for real VLESS/REALITY transport,
and P9–P11 for fallback and client-IP preservation. Do not promote
`proxy_protocol_compatibility` or `traffic_acceptance` to PASS from this CI
test alone.
