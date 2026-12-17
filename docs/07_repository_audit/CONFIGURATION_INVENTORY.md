# Configuration source inventory

**Reviewed branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Reviewed HEAD:** `d748221193ad55c40faf9d33edab370e89dc33ac`  
**Status:** source-path and sample-key inventory; schema is not frozen and runtime migration has not started.

This inventory covers the current installer-owned settings in `config/ports.env`, `config/services.env`, `config/domains.env`, and the optional `config/warp-masque.env`. It distinguishes values shown in examples from actual fallback behavior in code. All current env-file values are text at the file boundary; the target JSON schema should use native types.

## 1. Current files and load behavior

| File | Current role | Required today | Reader behavior |
|---|---|---:|---|
| `config/ports.env` | Listener ports, bind hosts and optional Shadowsocks bridge | Yes in `lib/config.sh` | Sourced by Bash; also parsed independently by Python checks and bridge adapter |
| `config/services.env` | Install paths, unit names, process hints, service toggles and backup paths | Yes in `lib/config.sh` | Sourced by Bash; independently parsed by Python lifecycle/preflight tools |
| `config/domains.env` | Panel/subscription/Node/WEB/Selfmask hostnames, Xray SNI and redirect policy | No globally; required by selected profiles/features | Main loader permits it to be absent; domain-dependent stages validate required values |
| `config/warp-masque.env` | Optional WARP/MASQUE overrides | No | Separate reader in `lib/warp_masque.py`; code defaults are used if file is absent |

The main `load_config` sources `ports.env`, then `services.env`, then `domains.env`. Later assignments can override earlier ones. The domains file is the only one explicitly optional in that loader. `scripts/mtproxyl-bootstrap-wrapper.sh` repeats the three-file source operation independently.

The sample values below are **current example/default candidates**, not a claim that every field is safely optional. The eventual schema must decide requiredness by install profile and feature, not by whether a sample line happens to exist.

## 2. Key inventory: ports.env

| Key | Example value | Target type / validation intent |
|---|---|---|
| `PUBLIC_HTTP_PORT` | `80` | Integer TCP port, 1–65535 |
| `PUBLIC_HTTPS_PORT` | `443` | Integer TCP port, 1–65535 |
| `HAPROXY_TARGET_PUBLIC_HTTPS_PORT` | empty | Optional nullable integer TCP port; explicit cutover target |
| `XRAY_LOOPBACK_HOST` | `127.0.0.1` | IP address or constrained host; loopback expected by current topology |
| `XRAY_LOOPBACK_PORT` | `1443` | Integer TCP port |
| `MTPROTO_BACKEND_HOST` | `127.0.0.1` | IP address or constrained host |
| `MTPROTO_BACKEND_PORT` | `15443` | Integer TCP port |
| `WEB_HTTP_HOST` | `127.0.0.1` | IP address or constrained host |
| `WEB_HTTP_PORT` | `15080` | Integer TCP port |
| `WEB_TLS_HOST` | `127.0.0.1` | IP address or constrained host |
| `WEB_TLS_PORT` | `15444` | Integer TCP port |
| `SELFSTEAL_HOST` | `127.0.0.1` | **Orphaned:** no production consumer found in tracked Bash/Python sources |
| `SELFSTEAL_PORT` | `8444` | Integer TCP port |
| `SS_BRIDGE_ENABLED` | `0` | Boolean; current accepted text values are 0/1 |
| `SS_BRIDGE_BIND` | `0.0.0.0` | **Orphaned:** only defaulted/exported by `lib/config.sh`; no production consumer found |
| `SS_BRIDGE_PORT` | `9999` | Integer TCP/UDP port; 2222 is reserved by current validation |
| `SS_BRIDGE_NETWORK` | `tcp,udp` | **Orphaned:** only defaulted/exported by `lib/config.sh`; no production consumer found |
| `SS_BRIDGE_METHOD` | `chacha20-ietf-poly1305` | **Orphaned:** only defaulted/exported by `lib/config.sh`; no production consumer found |

Only `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT` have active bridge consumers. The other three bridge keys are currently dead configuration: they are assigned defaults and exported by the common loader, but no production reader uses them in the scanned `modules/`, `installer/`, `scripts/`, `checks/` or `lib/` source. Remove them from the target schema unless a concrete bridge feature is implemented that consumes and validates them. The bridge has a second, narrower consumer: `checks/egamesapi-bridge-integration.py` reads only `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT`, validates quoted assignments and duplicate counts, and emits a shell adapter that reads the same two values without sourcing the file. `install.sh::persist_bridge_settings` writes those two keys by rewriting `ports.env`.

## 3. Key inventory: services.env

| Key | Example value | Target type / validation intent |
|---|---|---|
| `REMNAWAVE_DIR` | `/opt/remnawave` | Absolute path |
| `MTProxyL_DIR` | `/opt/mtproxyl` | Absolute path; mixed-case environment name is consumed by the HAProxy modules |
| `MTPROXYL_SETTINGS` | `/opt/mtproxyl/settings.conf` | Absolute file path |
| `MTPROXYL_BOOTSTRAP_PORT` | `24443` | Integer TCP port |
| `HAPROXY_CONFIG` | `/opt/mtproxyl/haproxy-custom.cfg` | Absolute file path |
| `HAPROXY_BIN` | `/opt/mtproxyl-haproxy/sbin/haproxy` | Absolute executable path |
| `HAPROXY_SERVICE` | `mtproxyl-haproxy.service` | Constrained systemd unit name |
| `HAPROXY_SNI_BOOTSTRAP_PORT` | `24444` | Integer TCP port |
| `MTPROXYL_DIRECT_BACKEND_HOST` | `127.0.0.1` | IP address or constrained host |
| `MTPROXYL_LISTENER_PROCESS_HINT` | `logwatchd` | Optional process-name hint |
| `XRAY_SERVICE_HINT` | `remnanode` | Optional process/service hint |
| `NGINX_SOCKET` | `/dev/shm/nginx.sock` | Absolute socket path |
| `STATE_DIR` | `/var/lib/server-deployment` | Absolute state directory |
| `BACKUP_DIR` | `/var/backups/server-deployment` | Absolute backup directory |
| `BACKUP_SOURCE_DIR` | `/var/backups/server-deployment` | Absolute archive-source directory |
| `XRAY_LISTENER_PROCESS_HINT` | `rw-core` | Optional process-name hint |
| `ACME_WEBROOT_HOST` | `127.0.0.1` | IP address or constrained host |
| `ACME_WEBROOT_PORT` | `18080` | Integer TCP port |
| `ACME_LISTENER_PROCESS_HINT` | empty | Optional process-name hint |
| `XRAY_LISTENER_REQUIRED` | `1` | Boolean; current code uses 0/1 text |
| `XRAY_SEND_PROXY` | `0` | Boolean; current code uses 0/1 text |
| `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED` | `0` | Boolean operator attestation; current code uses 0/1 text |
| `MTPROTO_LISTENER_PROCESS_HINT` | `mtproxyl-telemt` | Optional process-name hint |
| `WEB_HTTP_LISTENER_PROCESS_HINT` | `mtproxyl-telemt` | Optional process-name hint |
| `STATIC_LISTENER_PROCESS_HINT` | empty | Optional process-name hint |
| `SELFSTEAL_BACKEND_PROCESS_HINT` | empty | Optional process-name hint |

Important semantics:
- `XRAY_SEND_PROXY` and `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED` are coupled safety controls, not independent user-facing toggles. The second is an operator attestation, not an Xray setting.
- `XRAY_LISTENER_REQUIRED` currently defaults to `0` in `lib/config.sh` if absent, although the committed example sets it to `1`.
- `ACME_WEBROOT_HOST` and `ACME_WEBROOT_PORT` currently default in `lib/config.sh` to `127.0.0.1` and `18080`.
- `BACKUP_SOURCE_DIR` currently falls back to `BACKUP_DIR`, then `/var/backups/server-deployment`.
- Process hints are observational hints, not proof of process identity or service ownership.

## 4. Key inventory: domains.env

| Key | Example value | Target type / validation intent |
|---|---|---|
| `PANEL_DOMAIN` | `panel.example.com` | Normalized DNS hostname |
| `SUBSCRIPTION_DOMAIN` | `sub.example.com` | Normalized DNS hostname |
| `SELFSTEAL_DOMAIN` | `node.example.com` | Normalized DNS hostname |
| `SELFMASK_DOMAIN` | `mask.example.com` | Optional/feature-required normalized DNS hostname |
| `WEB_DOMAIN` | `cdn.example.com` | Feature-required normalized DNS hostname |
| `REMNAWAVE_SNI_DOMAINS` | `panel.example.com,sub.example.com,node.example.com` | Ordered unique array of normalized DNS hostnames |
| `HTTP_REDIRECT_DOMAINS` | empty | Empty/array/explicit `all` policy; preserve allowlist semantics |

The interactive domain wizard writes all seven keys, including empty redirect policy, as one generated file. The normal entry profile deliberately does not require the WEB domain file. A JSON schema must therefore express profile/feature-level requirements rather than marking every domain globally required.

## 5. Key inventory: warp-masque.env

These values come from `lib/warp_masque.py::DEFAULTS` and `config/warp-masque.env.example`. The file is optional.

| Key | Default | Target type / validation intent |
|---|---|---|
| `WARP_MASQUE_TRANSPORT` | `h2` | Enum: `h2` or `h3` |
| `WARP_MASQUE_TAG` | `warp-masque` | Xray outbound tag; current regex `[A-Za-z0-9_-]{1,64}` |
| `WARP_MASQUE_ENDPOINT_PORT` | `443` | Integer TCP/UDP endpoint port, 1–65535 |
| `WARP_MASQUE_SERVER_NAME` | `consumer-masque.cloudflareclient.com` | DNS hostname |
| `WARP_MASQUE_API_URL` | `https://api.cloudflareclient.com/v0a4471/reg` | HTTPS URL |
| `WARP_MASQUE_PANEL_API_URL` | `http://127.0.0.1:3000` | URL; local HTTP is permitted, remote Panel URL must use HTTPS |
| `WARP_MASQUE_CLIENT_VERSION` | `a-6.35-4471` | Non-empty version string |
| `WARP_MASQUE_MIN_XRAY_VERSION` | `26.10.31` | Dotted numeric version |
| `WARP_MASQUE_STATE_DIR` | `/var/lib/server-deployment/warp-masque` | Absolute state directory |
| `WARP_MASQUE_BACKUP_DIR` | `/var/backups/server-deployment/warp-masque` | Absolute backup directory |

`REMNAWAVE_API_STATE_FILE` is also present in the Python `DEFAULTS` dictionary with an empty value, but it is not in the env example and is not a persisted file setting today. The actual override is the process environment variable `SD_REMNAWAVE_API_STATE_FILE`; retain it as an explicit runtime integration override unless a separate requirement makes it part of the settings document.

## 6. Readers, writers and bypasses

### Readers

| Component | Current input behavior | Target action |
|---|---|---|
| `lib/config.sh::load_config` | Bash-sources ports, services, domains in that order; domains optional | Replace with validated settings CLI adapter |
| `scripts/mtproxyl-bootstrap-wrapper.sh` | Independently sources the same three files | Use the same validated adapter |
| `modules/09-remnawave-user-migration.sh` | Directly sources `services.env` instead of calling `load_config` | Remove bypass; use shared adapter |
| `modules/10-uninstall-self.sh` | Directly sources `services.env` to obtain state path | Remove bypass; fail closed on invalid settings |
| `installer/domain-wizard.sh` | Reads first matching assignment using grep; parses quotes naively | Use shared typed reader/writer |
| `lib/haproxy_bootstrap_manager.py` | Own parser for `services.env`; writes two PROXY guard flags | Shared loader/writer |
| `lib/haproxy_bootstrap_config.py` | Own parser for project settings supplied to the SNI builder | Shared loader |
| `checks/mtproxyl-offline-render.py` | Own parser for domains, ports and services; builds a restricted environment for pinned upstream rendering | Shared loader |
| `checks/mtproxyl-web-preflight.py` | Own parser for domains, ports and services | Shared loader |
| `checks/mtproxyl-readiness.py` | Parses MTProxyL `settings.conf`; project domains are command-line values | Keep MTProxyL parser separate; source project domain values from shared loader |
| `checks/egamesapi-bridge-integration.py` | Reads only bridge enabled/port values and generates a safe shell adapter | Consume the shared CLI; do not keep a second project-config parser |
| `lib/warp_masque.py::load_settings` | Separate permissive parser with code defaults | Shared loader and typed WARP/MASQUE section |

The parsers for MTProxyL's own `settings.conf`, HAProxy configuration, routing YAML and compatibility registry are **not** project settings parsers and should remain separate domain-specific parsers.

### Writers

| Writer | Current write scope | Target action |
|---|---|---|
| `install.sh::persist_bridge_settings` | Rewrites `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT` in `ports.env` | Shared atomic writer |
| `installer/domain-wizard.sh` | Replaces seven domain keys by writing a new `domains.env` and backing up the old file | Shared atomic writer; preserve explicit wizard backup policy |
| `lib/haproxy_bootstrap_manager.py` | Updates `XRAY_SEND_PROXY` and `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED` in `services.env` | Shared atomic writer with coupled safety validation |
| `checks/egamesapi-bridge-integration.py` | Emits an adapter snippet that reads the bridge settings; it does not own the canonical settings file | Adapter reads shared CLI output |

No other canonical writer was identified in the scanned Bash/Python source files. This is a source inventory statement, not a claim that every indirect third-party or operator edit is observable.

## 7. Runtime environment overrides (not persisted settings)

Keep these distinct from settings keys unless a separate design decision says otherwise:

- `SD_ROOT` / `ROOT_DIR`: repository/runtime location.
- `SD_DOMAINS_FILE`: optional path override used by the MTProxyL bootstrap wrapper for the domains input.
- `SD_REMNAWAVE_API_STATE_FILE`: optional path override for the shared Remnawave API state file.
- `SD_LANGUAGE`: operator UI language.
- `SD_MODE`, `SD_DRY_RUN`, `SD_STAGE` and related execution controls: process invocation state, not persistent installer configuration.

The wrapper's `SD_DOMAINS_FILE` override must be retained as a narrow path injection point or deliberately removed as part of the clean-install contract; it must not silently cause the wrapper to read a second configuration document.

## 8. Test and fixture inventory

The source scan found configuration fixtures or assertions in at least:

- `tests/backup-archive-validation.py`
- `tests/backup-dry-run.sh`
- `tests/backup-restore-safety.sh`
- `tests/cascade-config.sh`
- `tests/egamesapi-bridge-adapters.sh`
- `tests/egamesapi-bridge-integration.sh`
- `tests/entry-preflight.sh`
- `tests/haproxy-bootstrap-sni.py`
- `tests/haproxy-bootstrap-stage.py`
- `tests/haproxy-optional-sni.py`
- `tests/haproxy-stage-readiness.py`
- `tests/install-cli-i18n.py`
- `tests/installer-contracts.py`
- `tests/installer-domain-wizard.py`
- `tests/mtproxyl-offline-render.py`
- `tests/mtproxyl-pinned-wrapper.sh`
- `tests/mtproxyl-readiness.py`
- `tests/mtproxyl-web-preflight.py`
- `tests/orchestration/bridge_wizard.py`
- `tests/orchestration/management_menu.py`
- `tests/orchestration/profiles.py`
- `tests/stage-logging.sh`
- `tests/uninstall-pty.py`
- `tests/warp-masque.py`

These tests must be migrated with their production consumers. Do not retain fixtures that only prove the obsolete env grammar after the JSON cutover.

## 9. Schema decision status

The following baseline decisions are captured in [CONFIGURATION_TARGET.md](CONFIGURATION_TARGET.md):

- One document with `ingress`, `network`, `services`, `domains`, `backup`, `cascade` and `warp_masque` sections.
- Required explicit `ingress.provider`: `MTPROXYL_MANAGED` or `EXTERNAL_HAPROXY`; no AUTO/fallback.
- Domains have no fake defaults and are required by profile/feature; `remnawave-cascade-entry` may omit them.
- JSON-native integer ports, booleans, nullable optional hints, typed arrays and tagged HTTP redirect policy.
- Port collision checks are protocol/address-aware; TCP+UDP sharing for the same bridge port is intentional.
- Xray PROXY sender and receiver-confirmation values are one managed lifecycle control, not separate UI toggles.
- Remove `SD_DOMAINS_FILE`; retain `SD_REMNAWAVE_API_STATE_FILE` only as a credential-store path override.
- Secrets remain outside the main settings document.

Candidate external provider defaults are now defined in the target architecture: package `haproxy`, binary `/usr/sbin/haproxy`, config `/etc/haproxy/haproxy.cfg`, service `haproxy.service`. Runtime discovery must verify the actual unit ExecStart/config path and block implicit takeover of pre-existing non-default config. External mode remains unavailable until provider implementation and disposable-VM acceptance.

The Shadowsocks bind/network/method settings are not carried forward because no production consumer exists; the current bridge contract actively consumes only enabled + port. The export map now has a parity regression: all 57 active legacy keys (including the case-sensitive `MTProxyL_DIR`) map to exactly one allowlisted export; the four orphaned keys are excluded, and six new target fields cover provider selection, external HAProxy paths and the WARP opt-in flag.

The source inventory itself is complete for the tracked Bash/Python files and current config examples. Four of the 61 current keys are orphaned: `SELFSTEAL_HOST` and the three unused Shadowsocks bridge fields. They should not be carried into schema v1 without a real consumer. Final field validators still require the two confirmations above. No runtime configuration code has been changed in this audit phase.
