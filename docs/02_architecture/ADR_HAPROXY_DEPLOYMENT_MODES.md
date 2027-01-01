# ADR: HAProxy Deployment Modes

- Status: **PARTIALLY IMPLEMENTED — provider selector, ownership discovery and fail-closed stage guards exist; independent HAProxy provisioning, transition recovery and runtime acceptance remain incomplete**
- Date: 2027-01-01
- Scope: VPS-2 / `brusvv/server-deployment`
- Current review checkpoint: `work/vps2-extendedplus-final-audit-20261229` at `0bc3e87660fb2a17579d9faa22bfe424cae4d3da`

## 1. Decision

Server Deployment will support two explicit HAProxy deployment modes:

1. `mtproxyl` — use the HAProxy instance installed and managed by MTProxyL. This is the default for new installations and the compatibility mode for the currently documented topology.
2. `independent` — use a separate HAProxy instance installed and managed by Server Deployment. MTProxyL must be adapted to expose its Telemt, Selfmask and WEB functions as local backends without competing for public listener ports.

The installer must show the choice explicitly. The selected mode is persisted in project configuration. No automatic mode switching is allowed.

The upstream source review initially used MTProxyL 1.9.7 and 1.9.9 as concrete reference releases for the `external-nginx` WEB topology. These are examples, not an allowlist or a maximum supported version. Server Deployment discovers official stable releases dynamically and separately evaluates release integrity, installed-source capabilities, topology compatibility and runtime acceptance. The complete `EXTERNAL_HAPROXY` provider remains BLOCKED for activation until provisioning, service ownership, generated fragment, rollback and disposable-host runtime behavior pass acceptance. Do not emulate an undocumented upstream option.

## 2. Context and current implementation

The current repository retains `MTPROXYL_MANAGED` as the default and has added the `EXTERNAL_HAPROXY` provider foundation. The provider selector, read-only runtime discovery, address-aware port ownership and fail-closed stage guards are implemented; the independent runtime adapter and full lifecycle are not yet accepted. The current source therefore supports mode selection and safe blocking, not a completed independent deployment. The managed path remains the implemented operational path:

- `modules/04-mtproxyl.sh` hands off to the pinned MTProxyL bootstrap wrapper. The documented bootstrap expects MTProxyL to install Telemt and its embedded HAProxy/Selfmask stack.
- `modules/05-haproxy.sh` is an adapter, not an installer. It requires MTProxyL settings `FRONT_SERVER='haproxy'` and `NGINX_CUSTOM_ENABLED='true'`, validates the active MTProxyL WEB + Selfmask layout, verifies that the selected systemd unit references the configured binary and config, patches only managed Remnawave SNI/backend portions, validates the candidate, backs up the config and reloads the matching service.
- `modules/13-haproxy-bootstrap.sh` adds/removes a temporary SNI bootstrap listener in the MTProxyL custom config.
- `lib/haproxy_config.py`, `lib/port-discovery.sh` and `checks/mtproxyl-readiness.py` are coupled to the MTProxyL configuration shape and backend names.
- `config/services.env` currently contains a single set of `HAPROXY_CONFIG`, `HAPROXY_BIN` and `HAPROXY_SERVICE` values. It has no mode selector or separate ownership model.
- The Extended profile declares one optional `proxy-stack` stage; the direct installer also exposes `mtproxyl` and `haproxy` stages. Existing orchestration must be retained or migrated without silently changing legacy semantics.

The repository README explicitly says that the HAProxy stage is not a standalone installer and expects the MTProxyL-managed custom configuration. Therefore the independent mode is new functionality, not a configuration toggle over the existing adapter.

### 2.1 Observed VPS snapshot (read-only evidence supplied on 2027-01-01)

The reported host state showed:

- `mtproxyl-haproxy.service` active, using `/opt/mtproxyl-haproxy/sbin/haproxy` and `/opt/mtproxyl-haproxy/conf/haproxy.cfg`.
- Its active config exposed public TCP/80 and loopback TCP/8444; it did not expose a public HAProxy TCP/443 listener in the captured snapshot.
- Remnawave `rw-core` owned public TCP/443 and loopback TCP/1443. Xray logs showed that the dedicated loopback inbound accepted PROXY protocol after the Config Profile change.
- A separate distro `haproxy.service` was also active/enabled, using `/usr/sbin/haproxy -f /etc/haproxy/haproxy.cfg`. Its config contained only `global` and `defaults` sections and no frontends/backends in the captured output.
- The repository's checked-in `config/services.env` points `HAPROXY_CONFIG` at `/opt/mtproxyl/haproxy-custom.cfg`, which differs from the active path reported by the host.

This is evidence of path/configuration drift and two active HAProxy daemons, not evidence that the independent mode is configured. The distro HAProxy process must not be stopped, repurposed or modified as part of this architecture work. Runtime inventory must determine actual ownership on the host before any future mode transition.

## 3. Configuration contract

Add a single explicit selector:

```bash
INGRESS_PROVIDER="MTPROXYL_MANAGED" # allowed: MTPROXYL_MANAGED | EXTERNAL_HAPROXY
```

Rules:

- New-install default: `mtproxyl`.
- Existing installations with no `INGRESS_PROVIDER`: resolve to legacy `MTPROXYL_MANAGED` only when existing MTProxyL ownership is positively established. Otherwise report an ambiguous legacy configuration and require operator selection; do not infer `EXTERNAL_HAPROXY`.
- Invalid values fail closed.
- Persist the value in the normal project configuration, not in an ephemeral shell variable.
- Do not use `auto` as a persistent mode. Discovery is a preflight input, not an owner-selection policy.
- Keep common backend/port settings separate from mode-specific runtime ownership settings.

Mode-specific settings should be explicit and independently validated. Proposed names (final names may be refined during implementation):

```bash
# MTProxyL-managed mode
MTPROXYL_HAPROXY_CONFIG="/path/discovered/from/active/unit"
MTPROXYL_HAPROXY_BIN="/path/discovered/from/active/unit"
MTPROXYL_HAPROXY_SERVICE="mtproxyl-haproxy.service"

# Independent mode
INDEPENDENT_HAPROXY_CONFIG="/etc/server-deployment/haproxy/haproxy.cfg"
INDEPENDENT_HAPROXY_BIN="/usr/sbin/haproxy"
INDEPENDENT_HAPROXY_SERVICE="server-deployment-haproxy.service"
```

The proposed independent config path is project-owned and must not overwrite `/etc/haproxy/haproxy.cfg` or any pre-existing administrator config. The proposed independent systemd unit must be project-owned and distinct from the distro `haproxy.service` and MTProxyL's unit.

## 4. Ownership invariants

The implementation must enforce these invariants before any write, service action or port migration:

1. Every public TCP listener endpoint (address + port) has exactly one declared owner.
2. A mode cannot start or reload while another HAProxy instance owns any of its target bind endpoints.
3. No stage may stop, disable, mask, overwrite or reload an unowned service.
4. The MTProxyL mode owns only the MTProxyL HAProxy config, binary and service. Server Deployment may patch only its documented managed sections.
5. The independent mode owns only its dedicated config, binary/package provenance and `server-deployment-haproxy.service`. It must not edit MTProxyL's config or the distro `/etc/haproxy/haproxy.cfg`.
6. MTProxyL backend processes and their data/config remain owned by MTProxyL. Server Deployment may change only settings proven necessary to make them local backends, with an explicit compatibility contract and backups.
7. Port checks must use address-family-aware listener inventory (IPv4/IPv6, wildcard/specific binds, TCP/UDP as applicable), not only a textual grep of one config.
8. The systemd unit's effective `ExecStart`, `ExecStartPre`, `ExecReload`, `EnvironmentFile` and config arguments must agree with the selected mode. A configured path alone is not proof of the active runtime.
9. Candidate config must pass syntax validation using the exact binary that the selected unit executes.
10. A successful reload/start must be followed by read-only verification of process identity, unit state, config path and expected listeners.

## 5. Mode topology

### 5.1 `mtproxyl`

- MTProxyL's embedded HAProxy remains the single owner of the public HTTP/HTTPS ingress endpoints assigned to this stack.
- Server Deployment validates the MTProxyL settings and active unit, then applies its managed SNI/Remnawave routing changes to the MTProxyL custom config.
- Telemt, WEB, Selfmask and static backends remain on their existing MTProxyL-defined loopback endpoints.
- The Xray/Remnawave backend is loopback-only. Sending PROXY protocol is allowed only after the dedicated Xray inbound has `acceptProxyProtocol=true` and the Node has loaded that profile; otherwise it stays disabled.
- The mode must preserve all non-managed MTProxyL frontends, ACLs, certificates, backends and directives.

### 5.2 `independent`

- Server Deployment's dedicated HAProxy service is the single owner of the public HTTP/HTTPS ingress endpoints assigned to the stack.
- The MTProxyL HAProxy service must not own those endpoints. Whether it can be disabled entirely or must remain on loopback-only binds is an upstream compatibility question, not an assumption.
- Telemt, Selfmask, WEB and static content must remain available as explicitly discovered and health-checked loopback backends.
- The independent config must provide equivalent routing for MTProto, WEB, Selfmask, ACME (when enabled), Remnawave SNI and Xray fallback.
- TLS certificate material and renewal ownership must be explicit. The independent service must not rely on MTProxyL-private HAProxy certificate aliases such as `@mtproxyl/site` unless a documented, read-only certificate handoff is defined.
- If MTProxyL's Selfmask or WEB implementation requires its embedded HAProxy for TLS termination, path routing or certificate management, the independent mode must either reproduce that contract through supported configuration or remain BLOCKED. Do not silently drop Selfmask/WEB functionality.
- MTProxyL must not regenerate or overwrite the independent HAProxy config.

## 6. MTProxyL compatibility gate (blocking)

The existing bootstrap path still invokes the MTProxyL-managed frontend by default and is not, by itself, the independent provider transition. The `EXTERNAL_HAPROXY` provider must use a separate, explicitly reviewed new-install path and a separate adoption/migration workflow for existing installations. The upstream `external-nginx` WEB frontend contract is one supported backend option; it must not be conflated with MTProxyL's own `--front nginx|caddy|haproxy` holder selection.

A read-only review of the repository's `config/mtproxyl-compatibility.json` narrows this further: versions 1.8.21–1.8.24 are marked reviewed only for the topology `remnawave-to-mtproxyl-haproxy; binary; mtproto; selfmask; web-disabled-bootstrap`. The registry pins source blobs for the built-in frontend and WEB code, but does not claim that an external HAProxy topology was reviewed. The current bootstrap wrapper's hard-coded `--front haproxy` therefore selects MTProxyL's embedded frontend, not the independent Server Deployment service.

Current upstream documentation describes a separate WEB frontend setting, `WEB_FRONTEND`, with `haproxy` and `haproxy-nginx` variants. It distinguishes these from the built-in `--front nginx|caddy|haproxy` holder selection:
- `WEB_FRONTEND=haproxy`: an already installed external HAProxy owns the public WEB frontend; MTProxyL does not edit its config, start its service or manage its certificate.
- `WEB_FRONTEND=haproxy-nginx`: external HAProxy owns the public listener and forwards TCP with PROXY protocol to MTProxyL Nginx, which continues TLS/site handling.
- The upstream docs describe `mtproxyl web haproxy-config` as the generated external-HAProxy configuration fragment. This is a useful candidate integration contract, not yet proof that the currently supported pinned releases implement it identically.

Sources for the upstream documentation reviewed on 2027-01-01:
- `https://github.com/Liafanx/MTProxyL` (current README, WEB frontend and external HAProxy sections)
- `https://github.com/Liafanx/MTProxyL/blob/main/mtproxyl.sh` (current CLI)
- `https://githubhelp.com/Liafanx/MTProxyL` (rendered upstream README excerpts describing `WEB_FRONTEND`, `haproxy-nginx` and the generated config fragment)

The registry is certification metadata for exact source/topology evidence, not a release-discovery allowlist. The release selector dynamically discovers stable SemVer releases and verifies immutable tag/commit identity, official archive metadata and SHA-256. A release absent from the registry may still be discovered and inspected; it must not be labelled certified or admitted to a production cutover without capability and runtime evidence. The new External-Nginx preflight does not require an exact registry entry. However, the legacy MTProxyL-managed WEB preflight still calls `verified_version()` and the offline renderer still pins MTProxyL 1.8.21. Those are residual path-specific restrictions, not global release-discovery rules; WP2.1b must either replace them with a tested capability/source contract or document their exact legacy scope. Do not claim every MTProxyL workflow is version-agnostic until these call paths are resolved. Compare the selected release's actual `lib/web.sh`, `lib/front.sh`, `lib/selfmask.sh`, `lib/settings.sh` and `mtproxyl.sh` against the required external-frontend behavior and test its generated fragment.

### 6.1 Two independent MTProxyL frontend dimensions

Do not collapse these settings into one option:

- `--front nginx|caddy|haproxy` / `mtproxyl front set ...` selects MTProxyL's own holder for Selfmask/TLS/site functionality.
- `WEB_FRONTEND=haproxy|haproxy-nginx` selects how an already-running external HAProxy participates in the WEB path.

The top-level Server Deployment choice remains only `MTPROXYL_MANAGED` versus `EXTERNAL_HAPROXY`. The independent adapter must choose and validate the compatible MTProxyL backend arrangement. It must not blindly pass `--front haproxy` and then start a second HAProxy. A likely candidate to test is an external HAProxy with MTProxyL Nginx retained as the TLS/site backend (`haproxy-nginx`); a bare external HAProxy (`haproxy`) is another candidate when Server Deployment owns the certificate and TLS termination. Neither is approved for the pinned baseline until the exact version's source and Selfmask/WEB behavior are verified.

### 6.2 Initial source-reference audit: MTProxyL 1.9.7 / 1.9.9

The earlier compatibility gate was too conservative about the existence of an upstream external-frontend contract. The exact upstream tags were inspected:

- MTProxyL **v1.9.7** resolves to commit `a21b81cfcf6168a920176ffab197b8d7d2effb15`.
- MTProxyL **v1.9.9** resolves to commit `9d608686ff41e51d4a076afd05fad992b4ecbeb2`.
- The relevant source blobs are identical in both tags:
  - `lib/web.sh`: `a029a7df57d365bf940b2b2e739bce4972b9e887`
  - `lib/front.sh`: `752fa53ba12d2d735a5878b1a3a8c44dd6df81e1`
  - `lib/selfmask.sh`: `5176f282d899e99a2677b3bb450e9ca42cec502e`
  - `lib/settings.sh`: `f6a12333a1944b08e0353eef1d11d7912748e970`

The exact v1.9.7 source contains a supported `external-nginx` path. Its implementation is not an undocumented guess:

1. `mtproxyl web frontend external-nginx` selects `WEB_FRONTEND=haproxy-nginx`.
2. If MTProxyL's own `FRONT_SERVER` is not `nginx`, the command switches it to nginx. When the current holder is in use, `front_switch nginx` prepares the new holder, regenerates the Selfmask configuration, saves settings and rolls back the setting/configuration on failure.
3. The generated external HAProxy fragment is obtained with `mtproxyl web haproxy-config`.
4. For the shared MTProto + WEB layout, the generated fragment is TCP mode on public :443, routes WEB SNI to MTProxyL nginx at `127.0.0.1:15444` with `send-proxy`, and sends the default traffic to the Telemt FakeTLS listener at `127.0.0.1:15443` with `send-proxy`.
5. MTProxyL nginx retains TLS termination, certificate ownership/renewal and the WEB decoy. The external HAProxy does not need a certificate in this mode.
6. MTProxyL source explicitly requires TCP/80 to be available for its ACME flow when Let's Encrypt is used. It also checks the backend/listener layout before enabling WEB.
7. The predicate for `haproxy-nginx` requires `FRONT_SERVER=nginx`; it is not equivalent to selecting MTProxyL's own `FRONT_SERVER=haproxy`.

Therefore the source review confirms that **Variant B is an upstream-supported topology in the two exact reference releases inspected**. This finding is not a claim that only those versions are supported. Each subsequently discovered stable release must be evaluated independently against the source capability contract and the actual generated fragment. It is the preferred first implementation target for Server Deployment's `EXTERNAL_HAPROXY` mode, with an important ownership boundary: Server Deployment owns the external HAProxy config/unit; MTProxyL owns its nginx config, certificate lifecycle, Telemt and the internal backend listeners.

This is source-level confirmation, not yet end-to-end acceptance of our adapter. In particular, the project must test the exact pinned release's `external-nginx` transition and generated fragment, confirm how the MTProxyL installer/bootstrap handles `--front nginx`, and prove that the MTProxyL HAProxy service is no longer enabled/owning conflicting public listeners after a controlled migration. The existing VPS must not be switched as part of this source audit.

7. The upstream README explicitly states that `haproxy-nginx` can keep Selfmask enabled: HAProxy owns the public port while MTProxyL Nginx continues to handle TLS and the decoy. MTProxyL retains certificate issuance and renewal, and public TCP/80 must remain available to its Nginx ACME path. This differs from bare `WEB_FRONTEND=haproxy`, which the README documents as incompatible with active Selfmask.
8. The supported upstream transition is `mtproxyl web frontend external-nginx`. In v1.9.7 its implementation switches the MTProxyL holder to Nginx when necessary, then persists `WEB_FRONTEND=haproxy-nginx`. The holder transition uses MTProxyL's own lifecycle: `front_switch` prepares the new holder and regenerates Selfmask config; activation stops other MTProxyL holders. Server Deployment must not reproduce those internal steps by guessing unit names or manipulating MTProxyL files itself.
9. Exact v1.9.7 and v1.9.9 source trees confirm that `lib/front.sh`, `lib/web.sh`, `lib/selfmask.sh` and `lib/settings.sh` are byte-identical across the two tags. Between those tags, `mtproxyl.sh` and `lib/web_hosts.sh` changed, along with other upstream release files. Thus the external-nginx frontend implementation itself did not materially change, but each release still needs its own immutable commit/archive/source pin.
10. The registry currently records certification evidence for selected exact releases/topologies. Entries for 1.9.7 and 1.9.9 remain `blocked` for project-level Variant B certification because disposable-host runtime acceptance is incomplete. This does not block dynamic discovery or read-only inspection of other stable releases. Upstream source review alone does not grant project compatibility status.

Relevant exact upstream source:
- `https://github.com/Liafanx/MTProxyL/blob/v1.9.7/lib/web.sh` — `web_frontend_is_haproxy_nginx`, `_web_haproxy_nginx_config`, `web_haproxy_config`, `web_set_frontend`, validation and status.
- `https://github.com/Liafanx/MTProxyL/blob/v1.9.7/lib/front.sh` — `front_switch`, `front_in_use`, service/config lifecycle.
- `https://github.com/Liafanx/MTProxyL/blob/v1.9.7/lib/settings.sh` — persisted `WEB_FRONTEND` and validation.
- `https://github.com/Liafanx/MTProxyL/blob/v1.9.7/README.md` — documented “HAProxy перед nginx MTProxyL” topology and commands.

Before implementation of the independent runtime adapter, inspect the exact pinned MTProxyL release and establish:

- Supported values and behavior for `FRONT_SERVER`.
- Meaning and lifecycle effects of `NGINX_CUSTOM_ENABLED`.
- Whether the installer can install Telemt and its auxiliary services without creating/enabling the embedded HAProxy service.
- Whether Telemt can run independently of the embedded HAProxy.
- How WEB and Selfmask are served, which processes own their backend ports, and whether their TLS termination requires the embedded HAProxy.
- Whether an external HAProxy mode exists, how it is configured, and whether it is part of the pinned version (not merely a newer upstream README).
- Which files and systemd units MTProxyL updates/recreates during install, update and service restart.
- How certificate issuance/renewal is integrated with the selected frontend.
- Whether disabling the embedded HAProxy preserves the MTProxyL upgrade path.

Evidence must include pinned source file/commit references, effective unit definitions and fixture/runtime tests. If any critical item is unknown, mark the independent mode BLOCKED rather than inventing an upstream setting.

## 7. Installer UX and lifecycle

The installer selector is part of the proxy-stack setup, before the MTProxyL hand-off:

```text
HAProxy deployment mode
1. MTProxyL-managed HAProxy (recommended)
2. Independent HAProxy (managed by Server Deployment)
```

- The choice is shown for new installations and saved.
- The chosen mode controls both the MTProxyL adapter and HAProxy adapter; no stage may independently infer a different mode.
- In `MTPROXYL_MANAGED` mode, the installer may invoke the existing pinned MTProxyL bootstrap and then the existing adapter.
- In `EXTERNAL_HAPROXY` mode, the installer must first pass the MTProxyL compatibility gate, install/prepare backend services without taking public ports, install the independent HAProxy package/config/unit, validate all backends, then activate the independent service.
- Existing installations must get a read-only mode inventory and explicit migration workflow. Do not re-run the third-party MTProxyL installer merely because a mode is selected.
- A mode change is a separate transaction: preview -> verify ownership -> backup all managed configs/units -> prepare candidate -> validate -> explicit confirmation -> controlled cutover -> verify -> commit. On failure, rollback only resources whose live identity/content still matches this operation's recorded before/after image.
- A normal `install.sh --run --stage haproxy` must not perform an implicit mode migration.
- Check-only and dry-run must not install packages, create/enable units, stop services, write configs or mutate MTProxyL settings.

## 8. Proposed code ownership

| Area | Responsibility |
|---|---|
| `config/services.env` | Persist `INGRESS_PROVIDER` and separate per-mode paths |
| `lib/haproxy_runtime.py` (new) | Read-only discovery of binary/unit/config/listener ownership; no writes |
| `lib/haproxy_mode.py` (new) | Mode validation, config resolution and policy contract |
| `modules/04-mtproxyl.sh` | Mode-aware MTProxyL bootstrap handoff; do not launch upstream installer before mode preflight |
| `modules/05-haproxy.sh` | Thin dispatcher to mode-specific adapters |
| `modules/13-haproxy-bootstrap.sh` | Use selected mode or explicitly refuse unsupported bootstrap in independent mode |
| `lib/haproxy_config.py` | Keep current MTProxyL-specific editing semantics; do not silently repurpose it as a generic renderer |
| `lib/haproxy_independent_config.py` (new) | Render/validate the project-owned independent config |
| `scripts/mtproxyl-bootstrap-wrapper.sh` | Pin and verify upstream behavior; never invent unsupported settings |
| Installer/profile orchestration | Ask once, persist once, pass the same mode to every child stage |

The exact file split may change after the upstream compatibility audit, but ownership must remain non-overlapping.

## 9. Acceptance contract

### Common tests

- Missing/invalid mode and legacy migration behavior.
- Effective systemd unit parsing, including drop-ins and environment files.
- Config path mismatch and binary mismatch fail closed.
- Wildcard IPv4/IPv6 bind conflict detection.
- Public port collision between MTProxyL, independent HAProxy, Remnawave and unrelated services.
- Candidate syntax validation with the selected binary.
- No write/service action in check-only or dry-run.
- Backup, failed reload, rollback and concurrent operator-edit preservation.
- SIGINT/SIGTERM and process death during mode cutover leave a recoverable journal state.
- Secrets are not written to logs or journal free-text.

### MTProxyL mode tests

- Existing MTProxyL config and all non-managed sections preserved byte-for-byte outside intended managed regions.
- Active unit/config/binary identity verified before patch and reload.
- Existing MTProxyL tests remain green.

### Independent mode tests

- No public listener remains owned by the embedded MTProxyL HAProxy after cutover.
- Telemt, Selfmask, WEB, static, ACME and Remnawave paths have fixture-level routing coverage.
- Backend services stay available through HAProxy restart and failed candidate activation.
- No modification to distro-owned `/etc/haproxy/haproxy.cfg` or `haproxy.service`.
- MTProxyL install/update/restart does not overwrite or re-enable the project-owned independent HAProxy.
- Reboot persistence and ownership verification on disposable Ubuntu 24.04.

### Runtime acceptance

CI and fixtures are necessary but insufficient. Independent mode remains NOT_ACCEPTED until disposable Ubuntu 24.04 proves:
- both modes can be provisioned from a clean host;
- the independent mode preserves Telemt, Selfmask, WEB and ACME behavior;
- exact public listener ownership is correct after activation and reboot;
- Remnawave SNI/fallback and PROXY protocol behavior work end-to-end;
- switching between modes and rollback do not interrupt unrelated services or overwrite administrator-owned config.

## 10. Known gaps and immediate next tasks

1. **P0 adapter gate:** implement and test the dynamic MTProxyL `external-nginx` integration for Variant B. Discover official stable releases without a fixed version allowlist; verify each selected release's immutable commit, archive SHA-256 and source capabilities; prove the generated HAProxy fragment and supported MTProxyL holder transition in fixtures before enabling the independent mode.
2. Capture complete read-only inventory of current VPS unit definitions, process executable paths, config hashes and listener ownership. Do not expose environment variables, command-line tokens or private key material.
3. Define a machine-readable port ownership plan and parser tests before implementing either adapter.
4. Implement the mode selector and config contract with legacy-safe behavior.
5. Keep the existing MTProxyL adapter unchanged while introducing independent mode behind a separate adapter.
6. Only after fixture and CI acceptance, run disposable-host runtime acceptance. Production VPS migration requires a separate plan and explicit approval.

### 10.1 Implementation checkpoint (2027-01-01)

The following non-mutating foundations are now implemented on the working branch:

- `lib/haproxy_runtime.py`: read-only inventory of the three known HAProxy systemd units, effective unit command/config references, running process executable and config arguments, and TCP listeners reported by `ss`. It distinguishes unit declarations from running-process evidence and records IPv4/IPv6 listener addresses.
- `lib/haproxy_mode.py`: pure policy for the canonical `INGRESS_PROVIDER` selector (`MTPROXYL_MANAGED` or `EXTERNAL_HAPROXY`). A new install defaults to `MTPROXYL_MANAGED`; an existing installation without a saved provider is inferred as MTProxyL-managed only when the active MTProxyL unit, executable, matching unit/process config paths and listener ownership all match. Ambiguous or conflicting legacy state requires operator selection. `EXTERNAL_HAPROXY` is never inferred.
- Fixture tests are registered in the fast CI suite.
- `lib/ingress/port_ownership.py`: pure candidate-bind evaluator for TCP/UDP and IPv4/IPv6 endpoints. It checks exact and wildcard overlaps, IPv4-mapped IPv6 addresses, conservative unknown dual-stack behavior, unknown listener ownership and candidate-plan self-conflicts. It does not inspect or mutate host state; integration into provider discovery and cutover preflight remains pending.

These helpers are not yet wired into installer orchestration or `modules/05-haproxy.sh`; `lib/haproxy_mode.py` is a policy primitive and does not change the read-only discovery command's `NOT_ADOPTED` behavior. There is no independent HAProxy renderer, package/unit installer, migration/cutover transaction or runtime acceptance yet. The current legacy adapter remains MTProxyL-specific and must not be repurposed as the independent adapter.

## 11. Non-goals

- No automatic migration or service restart on the current production VPS.
- No disabling or modifying either currently installed HAProxy service.
- No changes to Remnawave Config Profiles, Xray, nftables, DNS, MTProxyL certificates or public listeners as part of this ADR.
- No claim of Server Deployment compatibility until the pinned upstream contract passes project fixture and disposable-host runtime acceptance.
