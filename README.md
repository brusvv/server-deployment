# server-deployment

Safety-first Remnawave deployment helpers for the Extended+ Foreign Single host and the separate two-node cascade A → B, with optional MTProxyL + HAProxy ingress stack and Cloudflare WARP over Xray MASQUE.

> **Status: unmerged integration candidate, not a tagged release.** Canonical Integration is `feature/mtproxyl-haproxy-nginx-inspector` at `d87d0604994d71f1f21bcc5ab03ce5015a40a248`. PR #84 (`work/pr83-remediation-20261227`) is the sole Draft consolidation path for Ownership, Client Whitelist, Remnawave migration and preserved work. PR #70 is closed as superseded and was not merged; PR #83 is closed as superseded. PR #84 Fast/static and Integration/filesystem CI passed on source/test HEAD `281fde3bed0df3a264aed8615de8eba377791f0e` (run `52037031466`); subsequent status-only documentation changes do not alter the tested code. Independent Code/Security review remains pending. F-05 Panel-side CAS and Ownership VM/live systemd, Panel, Node, firewall and disposable-host acceptance remain open/not run. Runtime acceptance and MUP are not claimed. Extended+ is a single foreign host; Cascade A/B is a separate workflow. Review [the Extended+ VPS install and acceptance checklist](docs/extended-plus-vps-acceptance-checklist.md) before any isolated test deployment. The eGamesAPI combined Panel + Node mode is still documented upstream as not recommended for production.

## Branch and scope
### Remote bootstrap behavior

The bootstrap defaults to `main`. PR #84 is the only intended integration candidate; PR #70 and PR #83 are superseded and closed. Do not treat a feature branch as a production release. For an isolated code review, use an explicitly reviewed commit/ref and a disposable host. An existing checkout on a different branch is rejected; bootstrap does not silently switch branches.

The remote bootstrap supports both a local checkout and `curl | bash`. When the script is read from standard input, there is no usable local `BASH_SOURCE[0]` path; it clones the requested ref and re-executes the local checkout. Configuration loaded by the top-level installer is exported to child stage processes so modules receive the configured domains, ports and service paths.


This branch builds on the shared Remnawave API authentication and installation work and adds the Extended+ profile, source provider controls, scheduled local source refresh and guarded source rollback. For Extended+ use [`docs/extended-plus-vps-acceptance-checklist.md`](docs/extended-plus-vps-acceptance-checklist.md). The older [`FRESH_INSTALL_GUIDE.md`](docs/03_workstreams/remnawave/FRESH_INSTALL_GUIDE.md) documents the separate Cascade A/B workflow and should not be used as the Extended+ runbook.

The target topology is:

| Host | Role | Main responsibilities |
|---|---|---|
| **VPS A — Russia / Entry** | Client entry | VLESS + XHTTP inbound; registered Remnawave Node; optional Shadowsocks outbound to B |
| **VPS B — abroad / Panel + Exit** | Control plane and foreign egress | Remnawave Panel + its local Xray Node; optional Shadowsocks inbound from A; MTProxyL/Telemt and HAProxy |

The Panel and Exit Node intentionally share VPS B. The A → B transport is a separate, optional Shadowsocks bridge. The client-facing VLESS + XHTTP transport and the inter-node Shadowsocks transport are different layers.

For the one-host eGamesAPI combined Panel + Node install used by Standard/Extended/Extended+, see [the Remnawave runtime runbook](docs/04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md). In the previously reviewed eGamesAPI 3.8.4 Compose, `remnanode` and `remnawave-nginx` use host networking: `rw-core` owns host TCP/443, `rw-node` uses TCP/2222, and Nginx uses `/dev/shm/nginx.sock`. The current installer resolves upstream dynamically, so re-check the resolved Compose before relying on exact port ownership. Blank `PORTS` for host-network containers in `docker ps` is expected; do not assume public 443 is free for HAProxy.

### Traffic model

When the bridge is enabled, the intended eGamesAPI Geo Bridge policy is **`direct`**:

- Russian IP/domain destinations leave directly through VPS A.
- Other traffic selected by the Entry profile is sent through the Shadowsocks bridge and exits through VPS B.
- Telegram MTProto traffic is handled separately by Telemt on B; it does not traverse the A → B Shadowsocks bridge.

This is a geographic split, not a full tunnel. The bridge is disabled by default. Do not apply bridge routing rules while it is disabled or before the B-side inbound, A-side outbound and source-restricted firewall rule are working.

**VLESS Route is deferred** and is not part of this implementation phase.

## What the repository does

- Read-only inventory of the A/B servers with `checks/cascade-audit.sh`.
- Preflight validation of supported OS, configured domains and network ports.
- Optional installation of base system packages and creation of state/backup directories.
- Latest-upstream eGamesAPI source resolution before operator confirmation, post-install container checks, private source/script provenance and observed Docker image IDs/digests, plus guarded Nginx version hardening (`server_tokens off;`).
- Remnawave network-adapter guidance for the intended Xray loopback listener; it does not mutate a Config Profile.
- Latest official MTProxyL installer resolution with upstream checksum validation and recorded installer/component provenance; a reviewed local override remains supported.
- Read-only MTProxyL WEB + Selfmask readiness validation: checks the separate `SELFSTEAL_DOMAIN` (Remnawave Node), `SELFMASK_DOMAIN` (MTProxyL FakeTLS), `WEB_DOMAIN` and Remnawave SNI allowlist before HAProxy apply.
- A guarded HAProxy adapter that edits the active MTProxyL custom config, validates the candidate, backs up the active file and reloads the matching service.
- The intended one-host ingress reuses MTProxyL's built-in **HAProxy MTProxyL** frontend (not its external-HAProxy option): MTProxyL owns the HAProxy binary/unit and base TCP/SNI mux; Server Deployment patches the MTProxyL custom config with Remnawave SNI routes.
- Optional HTTP → HTTPS redirects and ACME HTTP-01 routing in the HAProxy adapter.
- Guarded eGamesAPI patchers for the Panel + local Exit topology and the optional bridge toggle/port policy.
- Shared Remnawave Panel API token management with secure state storage, optional post-install setup and reuse by WARP/MASQUE.
- Optional Cloudflare WARP over Xray MASQUE outbound management through Remnawave Config Profiles.
- Project-managed backup create/list/validate actions. Restore remains unavailable until its separate destructive recovery acceptance is complete.

### What it does not do automatically

- It does not reinstall the OS or clean an existing VPS.
- It does not install a second independent Remnawave stack.
- eGamesAPI and MTProxyL resolve current upstream source/release only when the operator chooses Install or Update. The exact commit, installer/script hashes, installed component version and observed container image IDs/digests are recorded in protected provenance state. This does not make upstream image tags, fallback downloads or third-party runtime dependencies immutable; disposable-host provenance and update acceptance are still required.
- It does not automatically create the A/B Shadowsocks inbound/outbound, service user/squad, routing rules or firewall allowlist. Those operations remain in the eGamesAPI Server Routing workflow and require operator confirmation.
- It does not automatically edit Remnawave `customResponseHeaders` or subscription-page branding; remove/replace the dummy `support-url` and customize the `profile-title` value manually in Panel settings.
- It does not automatically mutate the Remnawave inbound for the network adapter.
- It is not a standalone HAProxy installer. The HAProxy stage expects the MTProxyL-managed custom HAProxy config and service to exist and be active. The MTProxyL frontend must be selected as HAProxy and its generated config copied into/enabled as the custom config before the adapter runs. The SNI allowlist must include every Panel/Node/Subscription hostname that should reach the REALITY fallback, not only the REALITY serverName. The Xray backend has an opt-in `XRAY_SEND_PROXY=1` setting (default `0`); the stage also requires `XRAY_LISTENER_REQUIRED=1` and `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1`. The latter is an operator confirmation after the loopback Xray inbound has `acceptProxyProtocol=true` and Node has loaded it. This wiring is implemented and tested at parser level, but client-IP preservation is not yet proven end-to-end on the VPS.
- It does not configure the planned SelfSteal website choices.

## Important defaults

| Setting | Default | Meaning |
|---|---:|---|
| `SS_BRIDGE_ENABLED` | `0` | A → B Shadowsocks bridge disabled |
| `SS_BRIDGE_PORT` | `9999` | Proposed bridge port, TCP + UDP |
| `SS_BRIDGE_NETWORK` | `tcp,udp` | Bridge transport |
| `SS_BRIDGE_METHOD` | `chacha20-ietf-poly1305` | Shadowsocks cipher |
| `XRAY_LOOPBACK_HOST` | `127.0.0.1` | HAProxy → Xray backend host |
| `XRAY_LOOPBACK_PORT` | `1443` | HAProxy → Xray backend port |
| `ACME_WEBROOT_HOST:PORT` | `127.0.0.1:18080` | Optional ACME HTTP-01 webroot |
| `WARP_MASQUE_TRANSPORT` | `h2` | WARP transport; HTTP/2 over TCP/443 |

The bridge port must be free for both TCP and UDP on B and permitted by the provider. The default port is not assumed to be free. Port 2222 is excluded by the bridge settings validator because it is the eGamesAPI node-control default; verify the actual Node control port before deployment.

Historical MTProxy backend `127.0.0.1:15443/tcp` is **not** the Shadowsocks bridge. Do not reuse it for the bridge.

## Before deployment: audit both VPSs

Run the read-only inventory separately on each host:

```bash
sudo bash checks/cascade-audit.sh A
sudo bash checks/cascade-audit.sh B
```

Use the matching role argument on the matching VPS. The audit reports OS/resources, interfaces/routes, listening sockets, relevant systemd units, Docker names/images/status/ports and firewall state.

On VPS B the audit also checks `/opt/remnawave/nginx.conf` for `server_tokens off;`, validates the `remnawave-nginx` config with `nginx -t`, and prints a manual checklist for Remnawave subscription response headers. It does not query Panel credentials or subscription UUIDs.

The audit deliberately does not read secrets, service environment variables, Docker environment variables or process command lines. Its output can still contain public/private IP addresses, hostnames and firewall source addresses. Review and redact it before sharing.

Before changing an existing server, save the audit output and make an independent backup of important application data and configuration. The project backup is not a substitute for a full VPS/provider snapshot.

## Requirements

- Debian or Ubuntu; other distributions are not supported by preflight.
- Root access for execution stages.
- Python 3 (installed by the System stage), Bash and the other utilities installed by the System stage.
- DNS records for the configured domains.
- Public TCP 80/443 available when deploying the B-side web/HAProxy stack.
- Network access to GitHub for resolving current eGamesAPI and MTProxyL upstream sources; an operator-reviewed local MTProxyL installer override is also supported.
- For the A → B bridge: verified A source/egress address, B listener port availability and provider/firewall support for TCP and UDP.

Do not assume A and B have a private network. Verify provider support, routes and MTU before choosing private addressing. If using public addresses, identify A's actual source address as seen by B (including NAT).

## Install this branch

The bootstrap defaults to `main`. Use the default branch for ordinary installation. To test an integration candidate, select its exact reviewed commit/ref explicitly and only on a disposable host. The bootstrap validates that an existing checkout is already on the requested branch and will not switch it automatically.

Install this development branch on each VPS explicitly. Bootstrap needs Git before the project can run its own System stage:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates git

sudo git clone --filter=blob:none --no-checkout --depth 1 --single-branch \
  --branch reconcile/profile-readiness-inspector-2026-12-22 \
  https://github.com/brusvv/server-deployment.git \
  /opt/server-deployment

sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
sudo git -C /opt/server-deployment checkout --quiet
cd /opt/server-deployment
```

The deployment checkout omits all `*.md` files and the `docs/` directory. `--filter=blob:none` prevents Git from downloading excluded Markdown file contents.

For an existing full clone, run this once. It removes Markdown from the working tree and enables filtered future fetches:

```bash
sudo git -C /opt/server-deployment config extensions.partialClone origin
sudo git -C /opt/server-deployment config remote.origin.promisor true
sudo git -C /opt/server-deployment config remote.origin.partialclonefilter blob:none
sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
```

Future updates can use the filtered `origin` remote:

```bash
sudo git -C /opt/server-deployment fetch --filter=blob:none origin reconcile/profile-readiness-inspector-2026-12-22
sudo git -C /opt/server-deployment merge --ff-only FETCH_HEAD
```

A previously downloaded full clone keeps old Markdown Git objects inside `.git`; sparse checkout removes their working-tree copies but cannot retroactively undo the initial transfer or shrink the existing object pack. A fresh filtered clone avoids that initial transfer entirely.

```bash
cd /opt/server-deployment
sudo cp config/domains.env.example config/domains.env
sudo chmod 0600 config/domains.env
sudoedit config/domains.env
```

Set real host-specific values in `config/domains.env`.

Set real host-specific values in `config/domains.env`. The current preflight requires `WEB_DOMAIN`; `PANEL_DOMAIN`, `SUBSCRIPTION_DOMAIN` and `SELFSTEAL_DOMAIN` are used by the Remnawave stage. For VPS A, keep Panel and Subscription domains pointing to B but set `SELFSTEAL_DOMAIN` to A. Do not copy B's file to A unchanged.

For Extended+ installation and acceptance, follow the [Foreign Single VPS checklist](docs/extended-plus-vps-acceptance-checklist.md). For the separate Cascade A/B workflow, see the [cascade fresh-install runbook](docs/03_workstreams/remnawave/FRESH_INSTALL_GUIDE.md).

Review `config/ports.env` and `config/services.env` before running anything. Keep `SS_BRIDGE_ENABLED="0"` until the B-side inbound, A-side outbound and source-restricted firewall rule have been created and verified.

Run the read-only preflight:

```bash
sudo ./install.sh --check
```

Check-only is the default. It does not install packages, run external installers, register WARP or mutate a Remnawave Config Profile.

## Server management

Open the bilingual management menu independently:

```bash
sudo ./manage.sh
```

The root `manage.sh` also provides a small non-interactive, read-only CLI. It does not require a TTY:

```bash
sudo ./manage.sh --help
sudo ./manage.sh routing status --json
sudo ./manage.sh ingress haproxy-bootstrap status
sudo ./manage.sh ingress haproxy-bootstrap status --json
sudo ./manage.sh ingress mtproxyl inspect
```

These initial commands reuse the existing component inspectors. Mutating operations are intentionally not exposed through the shared CLI yet; use the component workflows and their own confirmations. Calling `manage.sh` without arguments continues to open the interactive menu.

The menu exposes guarded operations: create/list project backups (restore remains disabled), configure shared Remnawave API credentials and WARP/MASQUE, run the read-only cascade audit for VPS A or B, configure local Shadowsocks Bridge settings, run read-only preflight checks, and manage installed components. The **Routing & Protection** submenu provides status and previews for Client Whitelist, Xray Server RU Guard and nftables RU Guard, pinned DLC preparation, local whitelist-artifact generation, local source editing, and source auto-update controls. Auto-update refreshes only local source pins and generated files; it does not update Panel templates, Config Profiles or nftables. Large source diffs require explicit approval. The menu also exposes a guarded rollback of the latest local source promotion; it does not revert live Panel or firewall state. Client Whitelist uses a separate least-privilege API token; it does not broaden the Config Profile token. Live APPLY remains in the component CLIs and requires separate typed confirmation. Backup restoration is currently unavailable; bridge configuration requires explicit interactive confirmation. The bridge wizard saves desired local settings only; it does not create live eGamesAPI routing, inbounds, outbounds or firewall rules.

## Installation workflow

When started with no arguments in an interactive terminal, `./install.sh` first asks for the interface language (English or Russian) on first launch and stores the choice in the invoking user’s `~/.config/server-deployment/selected_language` file with restrictive permissions. Later launches reuse that choice. The top-level menu separates **Install** from **Manage server**. The management menu provides backup creation/listing/validation (Restore remains disabled), shared Remnawave API authentication, WARP/MASQUE management, a read-only A/B cascade audit, the explicit Shadowsocks Bridge settings wizard (local configuration only), and read-only preflight checks. The installation menu then offers:

1. **Обычная установка Remnawave** — eGamesAPI combined Panel + local Node mode (also includes its subscription page/reverse proxy), followed by an optional shared API-token setup. Upstream warns this combined mode is not recommended for production.
2. **Remnawave + дополнительные компоненты** — the extended single-host profile with shared API-token setup, one optional MTProxyL + HAProxy ingress stage (including Xray preparation) and optional WARP/MASQUE.
3. **Extended+ — защита и whitelist** — the Foreign Single profile: Panel + local Node, mandatory Config Profile API token and Routing & Protection (Client Whitelist, Xray Server RU Guard and host-wide nftables RU Guard). Use it only on a single foreign host, not on Cascade VPS A or VPS B. Each APPLY is separate and typed.
4. **Каскад Remnawave** — asks whether this machine is VPS A (Entry) or VPS B (Panel + Exit); the shared API-token stage runs only on B.

The selected profile and its stage list are shown before confirmation. **Yes** starts it, **No** returns to profile selection, and **Exit** closes the installer. No system changes are made before the confirmation. Required system preparation and eGamesAPI installation have their own confirmations and fail closed on refusal. Optional stages distinguish a user skip (exit 10), a failed optional integration (exit 11), and a manual runtime hand-off (exit 12 / MANUAL_REQUIRED). A manual hand-off is listed explicitly and never becomes PASS merely because stored Config Profile settings passed a GET-only inspection. The proxy-stack stage is blocked until the dedicated loopback inbound and live Node hand-off are verified. Non-interactive no-argument execution remains check-only.

**Reproducibility limitation:** the normal install path resolves the current eGamesAPI upstream `main` and current MTProxyL stable release when the operator selects Install or Update. It records the resolved source commit, installer/script hashes, installed component versions and observed container image IDs/digests in protected state. eGamesAPI may still reference mutable Docker tags and fallback source downloads; recorded image IDs/digests are evidence of what was installed, not an immutable lock that controls all upstream dependencies. For a reproducible deployment, review and lock every required image/source before installation, then verify the actual installed IDs against that lock on a disposable host.


The profiles intentionally reflect current implementation boundaries. Standard installs the eGamesAPI Panel + local Node, validates the running containers and applies guarded Nginx hardening; shared API setup is separately represented in the selected profile. eGamesAPI's combined Panel + Node mode is still documented upstream as not recommended for production; separate Panel-only / Node-only modes remain the upstream-recommended deployment model. Extended adds the manual Xray loopback/PROXY-protocol hand-off and an optional MTProxyL + HAProxy proxy stack. Extended+ adds mandatory API authorization and Routing & Protection (Client Whitelist, Xray Server RU Guard and host-wide nftables RU Guard), plus durable execution journaling and recovery-required blocking. The dedicated loopback inbound is not created by this helper: the operator must configure the profile, enable it for the intended Node, redeploy it and verify the live listener before enabling HAProxy. Cascade Entry/Exit remain separate roles and do not automatically create the live A→B bridge.

The repository stages are deliberately separated:

1. **Preflight** — checks OS, configured domains, DNS and ports.
2. **System** — after confirmation, installs base packages and creates state/log/backup directories.
3. **eGamesAPI + Remnawave** — resolves the current upstream `main` commit, displays the resolved version and requires operator confirmation before running the installer. The compatibility prefill selects Nginx automatically because the managed post-install audit/hardening path targets `remnawave-nginx`; Caddy is not supported by this wrapper. After eGamesAPI exits, the stage audits the Panel, database, cache, Nginx, subscription-page and local Node containers, records image IDs/digests and applies guarded Nginx hardening. The exact upstream commit, installer/script hashes and observed image provenance are stored in the protected component manifest.
4. **Shared Remnawave API** — an optional interactive setup that logs in as a Panel administrator, issues a Server Deployment API token, verifies it with `GET /api/config-profiles` and stores it in `/var/lib/server-deployment/remnawave/api.json` (directory `0700`, file `0600`). It is separate from the Subscription Page token created by eGamesAPI. Declining does not block the base installation; configure it later from Manage server.
5. **MTProxyL + HAProxy ingress** — one optional profile stage first requires the manual Xray loopback/PROXY-protocol hand-off, then resolves the current official MTProxyL installer/latest stable release and requires operator confirmation. It leaves WEB disabled during bootstrap, enables MTProxyL's custom-config mode, and uses the SNI lifecycle manager for the temporary Remnawave listener. If the required loopback inbound is not verified, the stack remains blocked with MANUAL_REQUIRED. Public Xray :443 is preserved; WEB + final HAProxy :443 cutover remain later acceptance-gated work. The Remnawave profile is never edited automatically.
6. **Validation** — checks domains, ports and services.
7. **WARP MASQUE** — optional interactive setup; the default is No. WARP uses the shared Remnawave API credentials.

Run logs are stored under `/var/log/server-deployment` with a `0700` directory and `0600` files; child-stage output and exit failures are captured. eGamesAPI and MTProxyL interactive installer output is sent directly to the controlling terminal and excluded from persistent logs because it may contain generated credentials.

The direct command `sudo ./install.sh --run` does **not** open the Shadowsocks Bridge wizard. Bridge settings remain an explicit opt-in via `sudo ./install.sh --configure-bridge`, which saves desired local settings only; it does not create or remove live bridge components. The full direct-run stage sequence creates the project backup immediately after preflight and before system/package changes.

### Run modes and individual stages

```bash
# Read-only checks (default)
sudo ./install.sh --check

# Run the full interactive stage sequence
sudo ./install.sh --run

# Run a single stage
sudo ./install.sh --run --stage preflight
sudo ./install.sh --run --stage system
sudo ./install.sh --run --stage remnawave
sudo ./install.sh --run --stage api
sudo ./install.sh --run --stage adapter
sudo ./install.sh --run --stage proxy-stack

# Advanced: run either underlying step separately
sudo ./install.sh --run --stage mtproxyl
sudo ./install.sh --run --stage haproxy
sudo ./install.sh --run --stage validate
sudo ./install.sh --run --stage backup
sudo ./install.sh --run --stage warp-masque
```

Available stages: `preflight`, `system`, `remnawave`, `api`, `adapter`, `proxy-stack`, `mtproxyl`, `haproxy`, `haproxy-bootstrap`, `haproxy-bootstrap-disable`, `validate`, `backup`, `warp-masque`, `routing-protection`. Use `proxy-stack` for the normal profile flow; the individual `adapter`, `mtproxyl` and `haproxy` stages remain available for advanced/manual recovery. Extended+ coordinates the full required stage sequence through the interactive profile menu; do not run `routing-protection` as a substitute for Panel/API setup.

The eGamesAPI stage resolves the current upstream branch at execution time and uses its bundled `src/` files when present. The upstream script may still fetch missing-module/language fallbacks and external runtime scripts; its resolved commit is recorded as provenance, not a complete dependency lock. The optional proxy-stack stage uses the reviewed latest-upstream MTProxyL wrapper; a local installer override remains available for explicitly reviewed use:

```bash
export MTPROXYL_INSTALLER_LOCAL=/root/installers/reviewed-mtproxyl-installer.sh
```

If an optional component is declined or not available, it is reported as **skipped** (exit 10). If an optional integration fails, the profile continues but records it as **not completed** (exit 11). A manual runtime hand-off is **MANUAL_REQUIRED** (exit 12) and remains incomplete; the profile may continue only through safe later stages. None of these statuses is reported as a successful installation. Declining required system preparation or eGamesAPI installation stops the profile.

## A/B Shadowsocks bridge

### Settings

The bridge settings are in `config/ports.env`:

```bash
SS_BRIDGE_ENABLED="0"
SS_BRIDGE_BIND="0.0.0.0"
SS_BRIDGE_PORT="9999"
SS_BRIDGE_NETWORK="tcp,udp"
SS_BRIDGE_METHOD="chacha20-ietf-poly1305"
```

Use the local wizard to record the intended state:

```bash
./install.sh --configure-bridge
```

It validates the port, writes a timestamped backup of `config/ports.env` and changes only that local file. It does not create an inbound/outbound, change a firewall or modify a Remnawave profile. `./install.sh --run` does not implicitly open this wizard; invoke `./install.sh --configure-bridge` explicitly. Check-only and non-interactive runs never prompt.

Changing the configured port while a bridge is active does not migrate its existing inbound, outbound or firewall state. Run eGamesAPI Teardown first, then recreate the bridge with the new port. Setting the local flag to `0` is not a teardown command.

### eGamesAPI adapters for Panel + local Exit on B

The upstream eGamesAPI Server Routing module normally rejects an Exit host that resolves to the same public IP as the Panel. This topology intentionally places Panel + Exit on B. The repository includes a narrow compatibility patch that permits the same-box case only when the matching Node already exists, is connected and has an active profile. It does not install a Node or change Panel objects.

On B, locate the actual module:

```bash
sudo find /opt/remnawave -type f -name server_routing.sh -print
```

Check and apply the same-box compatibility patch:

```bash
sudo python3 checks/egamesapi-local-exit-compat.py --check /absolute/path/to/server_routing.sh
sudo python3 checks/egamesapi-local-exit-compat.py --apply /absolute/path/to/server_routing.sh
```

Then check and apply the bridge toggle/port/direct-mode adapters:

```bash
sudo bash checks/egamesapi-bridge-adapters.sh \
  --check \
  --config-file /opt/server-deployment/config/ports.env \
  --module /absolute/path/to/server_routing.sh

sudo bash checks/egamesapi-bridge-adapters.sh \
  --apply \
  --config-file /opt/server-deployment/config/ports.env \
  --module /absolute/path/to/server_routing.sh
```

Use the real checkout path if it is not `/opt/server-deployment`. The combined `--apply` flow requires typing `APPLY`, creates timestamped backups and verifies both patches. It modifies only the eGamesAPI module file; it does not create a Node, profile, inbound, service user/squad, firewall rule or live route.

If either patcher reports that the installed source differs from the expected context, stop. Do not manually bypass the same-box guard. Recheck compatibility after eGamesAPI updates because an upstream update may replace its cached module.

### Create and remove the live bridge

After the adapters are installed and verified, use eGamesAPI's own workflow under **Node extensions → Server Routing (bridge)**:

- Select B as the Exit and the intended Entry profile on A.
- Use the dedicated Shadowsocks bridge inbound on B and outbound/routing on A.
- Use the `direct` Geo Bridge policy for the Russia-Entry → foreign-Exit topology.
- Restrict B's bridge port to A's actual source address for both TCP and UDP.
- Confirm the bridge inbound, Entry outbound, routing and firewall state before sending user traffic through it.

The adapters force the configured bridge port and `direct` mode, and block new setup/attachment while the bridge is disabled. They do not perform the live eGamesAPI workflow for you.

**Teardown order matters.** Use eGamesAPI Teardown first to remove Entry routes/outbound, service user/squad and recorded UFW rules. Then inspect B's active Config Profile and remove only the dedicated bridge inbound, preserving every existing user-facing inbound. Only after teardown should you set `SS_BRIDGE_ENABLED="0"`. Do not simply stop the B listener while A still routes traffic through it.

See [the detailed cascade plan](docs/remnawave-cascade-bridge-plan.md) for the topology, routing order, firewall model, same-box compatibility rationale and implementation phases.

## MTProxyL, HAProxy and HTTP redirects

### Temporary Remnawave SNI bootstrap ingress

Manage the temporary SNI listener from **Server management → Network Services → Remnawave → MTProxyL SNI ingress**. The menu detects whether the managed HAProxy block and its TCP listener are actually active; it does not offer an enable action when the state is conflicting or ambiguous.

Before enabling, save `sockopt.acceptProxyProtocol=true` on the dedicated loopback Xray inbound (for example `Steal-Haproxy` on `127.0.0.1:1443`), assign that Config Profile to the intended local Node and restart the Node. Keep the existing public Xray inbound on `:443` separate and do not enable PROXY-protocol acceptance on it. The menu asks for an explicit `READY` attestation because it does not inspect or modify the Remnawave Config Profile.

After confirmation, the manager backs up `config/services.env`, sets `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1` and `XRAY_SEND_PROXY=1`, runs the read-only `haproxy-bootstrap` check and only then starts the apply stage. A failed check, failed apply or cancelled apply restores the original guard-flag values. The apply stage adds only the marked temporary SNI frontend and uses HAProxy `send-proxy` for the dedicated Xray backend.

The separate **Disable SNI ingress** action removes only that marked block, validates the candidate HAProxy file, creates a backup and reloads the same HAProxy service. It verifies that the bootstrap port is no longer listening while public Xray `:443`, loopback Xray and Telemt remain present. Only after a successful disable does the manager reset both guard flags to `0`. The menu does not change UFW/nftables rules; remove any separately added test-port firewall allowance yourself after disabling the listener.

The flags are lifecycle state managed by this menu and should not need manual editing. The menu does not change the Remnawave profile, restart the Node, change MTProxyL settings or alter public port `:443`.

MTProxyL/Telemt is a separate service on B. Its Telegram traffic is not part of the A → B Shadowsocks bridge.

The HAProxy stage is an **adapter** for the active MTProxyL-managed custom configuration. It requires:

- The configured HAProxy config, binary and MTProxyL settings file to exist.
- `FRONT_SERVER='haproxy'` and `NGINX_CUSTOM_ENABLED='true'` in MTProxyL settings.
- The configured systemd service to reference the same HAProxy config and binary.
- The service to be active before a live reload.

It discovers the existing port layout and changes only managed bind/server directives, Remnawave SNI routing and explicitly enabled HTTP/ACME rules. It validates the candidate with the configured HAProxy binary and creates a timestamped backup before replacement. If reload fails, it restores the previous file and attempts to reload it.

In interactive run mode:

- Option 1 adopts the port layout discovered from the active config.
- The adapter normally discovers internal backend ports from the active MTProxyL configuration and reuses a saved pending port plan automatically. There is no separate port-picker menu during the normal install.
- Option 0 exits without changes.

If a backend is not ready, Xray is not listening on the configured loopback endpoint, or a requested internal bind is occupied, the stage saves a root-only pending plan, returns a skipped status and does not replace or reload the active config. The dispatcher reports HAProxy as skipped rather than successful. Public HTTP/HTTPS ports are retained from discovery.

### HTTP → HTTPS and ACME

Redirects are opt-in through `HTTP_REDIRECT_DOMAINS` in `config/domains.env`:

- Only explicitly listed Host values receive same-host HTTP → HTTPS redirects.
- Unknown Host values receive 404 in hostname-allowlist mode.
- Set `HTTP_REDIRECT_DOMAINS="all"` to redirect every HTTP request handled by this HAProxy frontend, regardless of Host; ACME HTTP-01 paths remain excluded from redirect and are routed to the webroot backend.
- ACME HTTP-01 requests under `/.well-known/acme-challenge/` bypass redirects and are sent to the configured webroot backend.
- The default webroot endpoint is `127.0.0.1:18080` (`ACME_WEBROOT_HOST` / `ACME_WEBROOT_PORT`).
- The webroot service must already be listening when redirects are enabled.

The HAProxy stage does not install Certbot, issue certificates or rewrite existing certificate-renewal configuration. Leave `HTTP_REDIRECT_DOMAINS` empty to retain the default strict HTTP behavior.

The current HAProxy adapter sends hostnames in `REMNAWAVE_SNI_DOMAINS` to the Xray backend. It does not implement separate HTTPS reverse-proxy routes for the Panel or Subscription Page. Do not repurpose those SNI names for web applications until a separate route has been implemented and tested.

## Optional Cloudflare WARP over Xray MASQUE

WARP/MASQUE is an optional Xray outbound. It is independent of HAProxy, MTProxyL and the A → B Shadowsocks bridge.

The install flow offers optional setup; the default is No. It can also be managed later:

```bash
sudo ./manage.sh
```

The manager supports:

- Shared Remnawave API token creation/reconnection (separate from the eGamesAPI Subscription Page token).
- Remnawave Panel API connection through the shared token.
- WARP device registration/re-registration.
- Adding/updating and disabling the managed outbound in a selected Config Profile.
- Routing policy: outbound only, unmatched traffic, or selected domains.
- Switching between HTTP/2 (`h2`) and HTTP/3 (`h3`).
- Status and endpoint probe.
- Read-only structural inspection of a selected Config Profile.

Important limitations and safeguards:

- Xray-core **26.10.31 or newer** is required by the current configuration guard.
- HTTP/2 uses TCP/443; HTTP/3 requires outbound UDP/443.
- WARP does not provide a selectable country exit and is not an anonymity service.
- Adding the outbound alone does not redirect user traffic; routing must be selected explicitly.
- Profile changes require exactly one attached Node and a typed confirmation that it is the local VPS Node. The manager cannot independently verify a Node's physical host identity.
- A full Config Profile backup is created before each profile update; the result is read back and checked.
- The Panel API defaults to the local Backend at `http://127.0.0.1:3000`. Plain HTTP is accepted only for literal loopback addresses (`localhost`, `127.0.0.0/8`, `::1`); remote Panel URLs must use HTTPS. URL credentials, paths, queries and fragments are rejected.
- Forwarded proxy headers are added only for loopback Backend requests. They are not spoofed when connecting to a remote HTTPS reverse proxy.
- The read-only Config Profile inspector prints structural metadata (inbounds, outbounds, routing fields) without raw config values or secrets; it does not modify the profile.
- The shared Panel API token is stored in `/var/lib/server-deployment/remnawave/api.json` (directory `0700`, file `0600`). The helper queries the administrator-only `GET /api/tokens/scopes` catalog and requests only `config-profiles:list`, `config-profiles:get` and `config-profiles:update`, with a 365-day expiry. It fails closed if the exact endpoint scopes are not advertised; there is no wildcard fallback. The supported Panel baseline for this project is 3.0.0 or newer; pre-3.0 compatibility is not a goal. Live disposable-Panel acceptance is still required. The helper validates the administrator role claim in the login JWT but does not independently verify the JWT signature; the Panel validates the issued API token on subsequent calls. API credentials and private keys are stored outside the repository with restrictive permissions. Never commit `config/warp-masque.env`, state files or credentials.
- The consumer registration API is undocumented/reverse-engineered and may change. Registration requires explicit acknowledgement of Cloudflare's Terms. Re-registering creates a new device; it does not automatically revoke the previous registration.
- The endpoint probe is not a complete egress test. Verify the actual Xray routing and observed public egress separately.

Optional overrides can be placed in `config/warp-masque.env`; start from `config/warp-masque.env.example`. `WARP_MASQUE_PANEL_API_URL` defaults to the local Backend; use an HTTPS URL for a remote Panel. Check-only mode does not register a device or mutate a Remnawave profile.

## Configuration files

| File | Purpose |
|---|---|
| `config/domains.env` | Remnawave Panel / Subscription / Node domains, separate MTProxyL Selfmask and WEB domains, Xray SNI routing list and HTTP redirect policy; create locally from the example |
| `config/ports.env` | Public/internal ports, optional A/B bridge settings and the opt-in `HAPROXY_TARGET_PUBLIC_HTTPS_PORT` cutover target |
| `config/services.env` | Service paths, systemd unit, binary/process hints and temporary MTProxyL bootstrap port (`MTPROXYL_BOOTSTRAP_PORT`) |
| `config/warp-masque.env` | Optional WARP overrides; create locally from the example |

`PANEL_DOMAIN`, `SUBSCRIPTION_DOMAIN` and `SELFSTEAL_DOMAIN` are consumed by the eGamesAPI Panel + Node installer; their values are not automatically added to Xray SNI routing. `REMNAWAVE_SNI_DOMAINS` is the explicit allowlist of hostnames that the HAProxy ingress sends to Xray. For the MTProxyL WEB + Selfmask single-host ingress, include all three application hostnames that should reach Xray (Panel, Subscription and Node), plus any additional Xray SNI names. Do not include `WEB_DOMAIN` or `SELFMASK_DOMAIN` in that list. `WEB_DOMAIN` has its own SNI route to the WEB TLS frontend. `SELFMASK_DOMAIN` is the MTProxyL Selfmask / FakeTLS hostname and is distinct from the Node's `SELFSTEAL_DOMAIN`. The allowlist may remain empty only on deployments that do not need a separate Remnawave SNI route through this HAProxy adapter.

For a coordinated MTProxyL HAProxy migration, `HAPROXY_TARGET_PUBLIC_HTTPS_PORT` is empty by default, so normal adapter runs preserve the active public bind. Set it explicitly to `443` only after Xray has stopped listening on public TCP/443; the adapter refuses to apply the move while any process still occupies the target port and saves a pending plan instead.

Do not commit live `.env` files, domain inventories that reveal infrastructure, public IPs, credentials, UUIDs, Shadowsocks passwords, Telegram secrets, API tokens, private keys or certificates.

## Backups

Project backups are application/configuration file archives, not full VPS or database backups.

Available commands:
- Create archive: `sudo ./install.sh backup create`
- List archives: `sudo ./install.sh backup list`
- Validate an archive without applying it: `sudo ./install.sh backup validate /path/to/archive.tar.gz`

**Restore is temporarily disabled.** The previous direct extraction path could leave a partially restored system and did not provide transaction-safe rollback. The restore command now validates the archive and then fails closed without changing destination files. It will remain unavailable until staged no-follow application, a durable operation journal, rollback and fault-injection coverage are implemented.

Configure archive output and browse directories in the current `config/services.env`:
- `BACKUP_DIR` — destination for newly created archives.
- `BACKUP_SOURCE_DIR` — directory scanned for archives; defaults to `BACKUP_DIR`.

Creation uses unique names, restrictive directory/file permissions and validates archive paths and entry types before publishing. The validator rejects traversal, out-of-scope paths, duplicate entries, symbolic/hard links, special files, privileged permission bits and unsafe existing destination symlinks. Structural validation is not an application/database compatibility check.

The default directories are both `/var/backups/server-deployment`. The backup scope is the configured Remnawave, MTProxyL/HAProxy and repository config paths. It excludes Docker named volumes, PostgreSQL/Valkey data, `/etc/letsencrypt`, full `/etc`, firewall state and the VPS disk. Maintain provider snapshots and independent database/volume backups. Do not rely on project archives as a restore plan until transactional restore is re-enabled and rehearsed on disposable VMs.

## Single-VPS testing

The repository can be checked and its local components can be tested on one VPS, with `SS_BRIDGE_ENABLED="0"`. This is useful for validating the host setup, MTProxyL/HAProxy integration and optional WARP manager.

A single VPS is **not** a functional A → B cascade test. It cannot validate the geographic split, cross-server transport, source-restricted firewall, foreign egress address or independent failure behavior. Do not describe a loopback/two-process test as proof of the real cascade.

## Development and tests

Run the repository test suite from the checkout:

```bash
bash tests/shellcheck.sh
```

CI runs shell checks, Python compilation, local regression tests and a pseudo-terminal simulation of all five installer profile variants, including Extended+ Routing & Protection stage order, optional-stage skips and mandatory-stage failure handling. Live Panel/firewall acceptance is still required for Extended+. The full disposable-VM integration matrix is documented in [the installer validation plan](docs/installer-validation-plan.md); CI does not install eGamesAPI or modify a live VPS.

## Project layout

- `config/` — local configuration examples and tracked defaults.
- `modules/` — installer stages.
- `lib/` — shared shell/Python logic.
- `checks/` — read-only audits and guarded eGamesAPI adapters.
- `tests/` — regression tests.
- `docs/` — [structured documentation index](docs/README.md), architecture (including [shared Remnawave API auth](docs/02_architecture/REMNAWAVE_API_AUTH.md)), workstreams, validation plans and historical baselines.
- [Client Whitelist manual sources and DLC update process](docs/client-whitelist-sources.md).
- [Extended+ Foreign Single install profile and protection scope](docs/extended-plus.md).
- [Remnawave runtime, host-networked containers and port ownership](docs/04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md).
- [HAProxy + MTProxyL acceptance and safe 443 migration plan](docs/05_quality/HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md).
- `.github/workflows/` — CI workflows.

This project is not affiliated with eGamesAPI, Remnawave, MTProxyL, Telemt or Cloudflare.


### Uninstallation

The management menu has two separate destructive actions:

- **Remove installed components** currently fails closed before confirmation or mutation. Resource discovery by service name, Compose file location or configured path does not prove ownership, and the ownership ledger is not yet implemented. No detected service is stopped, no Compose project is shut down, and no component directory or state is deleted by this action.
- **Remove Server Deployment files only** removes the project checkout and its log/state directories. It does not stop or remove Remnawave, MTProxyL, HAProxy, Docker containers or volumes. The backup directory `/var/backups/server-deployment` is preserved.

Component removal will remain unavailable until the ownership ledger, resource-creation records and explicit adoption workflow are implemented and covered by tests. This is intentional: unknown or conflicting resources must be preserved. The separate self-removal action remains available and does not stop or remove installed services, containers or volumes. It does not flush UFW/nftables rules, uninstall Docker, remove shared Let's Encrypt certificates or delete arbitrary system packages. Remote cascade routes and WARP Config Profile entries must be reviewed separately. Project archives do not contain Docker volumes or database contents.
