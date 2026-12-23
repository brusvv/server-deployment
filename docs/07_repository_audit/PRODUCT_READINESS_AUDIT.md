# Product Readiness Audit — server-deployment

**Audit date:** 2026-12-23  
**Audited repository:** brusvv/server-deployment  
**Audited candidate:** feature/mtproxyl-haproxy-nginx-inspector  
**Canonical Integration HEAD:** b64b89dbf2c6aef7646f98dc8784cd0ed06887d9  
**Default branch:** main  
**Scope:** source-level product audit, execution-path tracing, GitHub/CI state, user journey matrix, MUP and operational acceptance plan.

> **Decision:** the repository is a substantial integration candidate with real installer, management, routing, protection and recovery implementations. It is not yet a production-ready release. The most important blockers are the absence of a reviewed release ref, the current eGamesAPI combined Panel+Node deployment model, incomplete runtime acceptance, manual Xray/Node and cascade hand-offs, and incomplete dependency/backup reproducibility.

## 1. Executive Summary

### 1.1 What exists today

The canonical Integration branch contains a real Bash/Python application rather than a collection of static screens. Its main executable surfaces are:

- Fresh-install bootstrap and profile dispatcher: install.sh, installer/main.sh and modules/.
- Interactive root management TUI: manage.sh, installer/manage.sh and installer/management/menus/.
- Read-only non-interactive CLI: installer/management-cli.sh.
- Remnawave API credential lifecycle and read-only inspectors: lib/remnawave_api.py, lib/remnawave_config_inspector.py and related routing modules.
- Client Whitelist generation and Panel template operations: lib/routing/client_protection.py and lib/routing/whitelist/.
- Xray Server RU Guard and nftables RU Guard: lib/routing/server_guard.py and lib/routing/nft_guard.py.
- Routing source selection, local overrides, pinned Git checkout, source promotion and scheduled refresh: lib/routing/source_provider.py, source_provider_transaction.py, domain_sources.py, source_auto_update.py and source_intelligence/.
- MTProxyL/HAProxy integration and a guarded temporary SNI bootstrap: modules/04–05, modules/13–15, scripts/ and checks/.
- WARP/MASQUE profile management: lib/warp_masque.py.
- Remnawave user creation/reconciliation migration helper: lib/remnawave-users.sh.
- Project configuration archive creation/list/validation, with Restore intentionally disabled: modules/07-backup.sh and lib/backup_*.
- Read-only host/deployment overview: lib/system_overview.py.

These are real code paths. However, the presence of a function or successful fixture test does not establish that the operation has been run successfully against a real supported Panel, Node, Docker Compose installation, systemd host or production traffic path.

### 1.2 What can be used now

**Safe to use immediately as read-only tooling, subject to normal host permissions:**

- Installer configuration/preflight inspection: `sudo bash ./install.sh --check` (the tracked `install.sh` mode is `100644`, so execute it through Bash).
- Profile-aware post-install read-only acceptance: `sudo bash checks/profile-acceptance.sh --profile remnawave-standard` (or the matching Extended, Extended+, Cascade Entry or Cascade Exit/Panel profile). It returns PASS/exit 0 only for the automated checks implemented for that profile; otherwise NOT_READY/exit 2.
- Command discovery: sudo ./manage.sh --help.
- Partial host/deployment overview: sudo ./manage.sh status --json.
- Read-only routing inspection, source listing, protection previews and status commands documented by the CLI.
- Read-only cascade audit: sudo ./manage.sh diagnostics cascade-audit --role A or B.
- Read-only Remnawave user/Node audit: sudo ./manage.sh remnawave users audit (interactive TTY required).
- Backup archive listing and structural validation for existing project archives.

**Implemented operations that are available through the interactive TUI but are not certified for production by this audit:**

- Project configuration archive creation.
- Shared Remnawave API token setup.
- Client Whitelist enable/disable/reconciliation and Panel template synchronization.
- Xray Server RU Guard apply/rollback.
- IPv4 nftables RU Guard apply/disable/restore.
- Routing source provider selection, local source editing, DLC checkout preparation, whitelist artifact generation and scheduled source refresh.
- WARP/MASQUE Config Profile operations.
- MTProxyL/HAProxy installation, custom configuration adaptation and temporary SNI bootstrap lifecycle.
- Remnawave user creation on a separate target Panel.

These write paths use confirmations, transactions or read-back to varying degrees. They still require the appropriate real Panel/Node and host acceptance before being treated as an operationally supported production procedure.

**Not ready or deliberately unavailable:**

- Production installation from a released and immutable product ref.
- Production-recommended separate Remnawave Panel-only and Node-only install paths.
- Fully automated A→B cascade deployment.
- Fully automated Xray Config Profile inbound creation and Node redeploy.
- Public ingress :443 cutover with end-to-end client IP/PROXY-protocol acceptance.
- General immutable Git/archive/APT dependency resolution across the installer.
- Complete backup of PostgreSQL/Valkey volumes, TLS material, firewall state and full VPS state.
- Restore Apply. The CLI explicitly refuses Restore without changing files.
- Automatic component uninstall. Component removal fails closed because ownership cannot yet be proven.
- Full application-health acceptance from the overview/status command.

### 1.3 Overall product decision

| Question | Audit answer |
|---|---|
| Can a user inspect a checkout safely? | Yes, the read-only CLI and preflight paths exist. |
| Can a developer exercise features on a disposable test host? | The code provides install and mutation paths, but a fresh VM acceptance run has not been performed in this audit. |
| Can a user deploy the current Integration branch to a production VPS safely on the evidence available? | No. There is no released immutable ref and required runtime gates have not passed. |
| Is the canonical branch the default bootstrap target? | No. Bootstrap defaults to main. |
| Are the two major workstreams integrated? | No. PR #70 and PR #71 remain separate Draft PRs. |
| Is Restore usable? | No. Disabled by design. |
| Is full cascade automation usable? | No. Several live eGamesAPI and Remnawave operations remain manual. |

### 1.4 Evidence limits

This audit was performed by reading canonical source files and GitHub refs, tracing code paths, inspecting CI workflows and reviewing the current PR/branch state. A local Git clone could not be completed because the execution environment could not resolve github.com. Therefore no claim is made that local tests were run in this session.

Canonical CI on the exact Integration HEAD did pass:

- Commit: b64b89dbf2c6aef7646f98dc8784cd0ed06887d9.
- GitHub Actions run: 51210934776.
- Fast and static regressions: SUCCESS.
- Integration and filesystem regressions: SUCCESS.

That CI result establishes the workflow's automated tests at the referenced commit, not a fresh Ubuntu VM installation, production API compatibility, live firewall enforcement, public ingress cutover or recovery from a real power loss.

## 2. Architecture Map

### 2.1 Major execution layers

~~~text
bootstrap install.sh
  ├─ resolve repository ref (SD_GIT_REF; default main)
  ├─ clone/update checkout with fast-forward-only policy
  └─ exec checkout/install.sh
       ├─ interactive profile selection: installer/main.sh
       │    ├─ profile scripts
       │    ├─ module dispatcher / optional-stage semantics
       │    └─ modules/00..15
       ├─ check/run stage execution
       └─ local config via lib/config.sh
            ├─ config/ports.env
            ├─ config/services.env
            └─ config/domains.env

manage.sh
  ├─ no arguments → interactive TUI: installer/manage.sh
  │    ├─ installer/management/menus/*
  │    └─ installer/management-actions.sh
  │         ├─ Bash module stages
  │         ├─ Python read/preview/apply providers
  │         ├─ Remnawave API helpers
  │         ├─ Docker/systemd/nftables operations
  │         └─ read-back / rollback / recovery reporting
  └─ arguments → installer/management-cli.sh
       └─ intentionally read-only command adapter

Core providers:
  ├─ lib/routing/*
  ├─ lib/remnawave_api.py
  ├─ lib/remnawave_config_inspector.py
  ├─ lib/warp_masque.py
  ├─ lib/system_overview.py
  ├─ lib/backup_*.py
  └─ checks/*

External state:
  ├─ Remnawave Panel API / database / Nodes
  ├─ Docker Engine and Compose projects
  ├─ systemd services/timers
  ├─ nftables kernel tables and persistent files
  ├─ Xray Node Config Profiles and runtime listeners
  ├─ MTProxyL/Telemt + MTProxyL-managed HAProxy
  └─ external Git/HTTP routing and installer sources
~~~

### 2.2 Sources of truth

| State | Current source of truth | Important limitation |
|---|---|---|
| Install-time variables | Three shell files: ports.env, services.env, domains.env | The separate JSON schema package is not the active installer source. |
| Remnawave API token | Private state JSON under STATE_DIR/remnawave/api.json | Runtime validity depends on the actual Panel and endpoint scopes. |
| Routing source definition | config/routing/sources/*.yaml plus private overrides/provider state | Static source manifests and downloaded RU-zone snapshots have different trust models. |
| Pinned external DLC checkout | Private checkout plus source manifest and provider selection | Remote source updates still depend on network access and ref resolution. |
| Client Whitelist lifecycle | Generated artifact/manifest, Panel template state, private lifecycle journal | Local lifecycle state is not proof of live subscription delivery to a client. |
| Server Guard | Panel Config Profile + private backup/evidence | A successful PATCH/read-back does not prove the target Node has loaded the profile. |
| nftables Guard | Kernel table + managed persistent rules/hook + backup | Current implementation is explicitly IPv4 RU Guard. |
| Ownership | Private ownership ledger and transaction state | A valid ledger does not prove every live resource is still in the claimed state. |
| Backup | Archive + private operation journal | Archive excludes database volumes, certificates and firewall/full-host state. |
| System overview | Bounded local inspectors | Overall status intentionally remains UNKNOWN in v1; protection is reported as readiness, not enforcement. |

### 2.3 Configuration contract split

The normal installer loads config/ports.env, config/services.env and config/domains.env through lib/config.sh. There is also lib/configuration/loader.py, schema.py, writer.py and cli.py, which define a strict JSON schema, secure reader/writer and environment exporter.

The inspected installer and management entrypoints do not use that JSON package as their source of truth. This is currently two parallel configuration mechanisms, not a completed migration to one canonical contract. Do not edit config/settings.json expecting the active shell installer to consume it.

### 2.4 Deployment topology and profile boundaries

| Profile | Actual stage behavior | Product boundary |
|---|---|---|
| remnawave-standard | Preflight, backup, system, eGamesAPI Remnawave, optional API, validation | Installs combined Panel + local Node. Upstream warns this combined mode is not recommended for production. |
| remnawave-extended | Standard + optional MTProxyL/HAProxy proxy stack + optional WARP/MASQUE | Xray loopback inbound and Node deployment still require a manual Remnawave hand-off. |
| remnawave-extended-plus | Extended + mandatory API stage + Routing & Protection + optional WARP/MASQUE | Three protection components apply sequentially; this is not a single atomic three-system transaction. |
| Cascade Entry A | Preflight, backup, system preparation, validation | Host preparation only. Does not automatically register Node, create inbound/outbound, routing or firewall. |
| Cascade Exit B | Combined eGamesAPI Panel + local Node, optional API/proxy/WARP | Does not complete A→B bridge automatically. |

## 3. Component Inventory

Status vocabulary: WORKING means the relevant execution path has direct evidence of operation in the repository's controlled test environment; it does not automatically mean live production acceptance. PARTIAL means some stages execute but a user-facing hand-off, integration or state transition remains. NOT_VERIFIED means the code exists but live compatibility/behavior has not been demonstrated. BLOCKED means a required dependency or release/acceptance gate is absent. DISABLED is a deliberate fail-closed product state.

| Component | Entry points and core files | State changed / external dependency | Test evidence | Product status |
|---|---|---|---|---|
| Bootstrap/update | install.sh | Git checkout at SD_GIT_REF; default main | Shell/installer contract and pseudo-terminal CI | PARTIAL — bootstrap works in code, but no released ref and main differs from canonical |
| Profile dispatcher | installer/main.sh, profiles/* | Stage execution and install logs | Profile orchestration CI | PARTIAL — optional/manual hand-offs can leave earlier stages installed |
| System packages | modules/01-system.sh | apt packages, directories, state/log paths | Shell/static tests | NOT_VERIFIED on a fresh VM |
| eGamesAPI install | modules/02-remnawave.sh, lib/egamesapi-install-state.sh | Docker Compose, Panel, local Node, DB/cache and Nginx | TTY fixture, source pin checks, container audit tests | PARTIAL — combined Panel+Node topology, not production-recommended upstream mode; images/dependencies are not fully locked in canonical |
| API token | modules/11-remnawave-api.sh, lib/remnawave_api.py | Private token file, Panel auth/token creation | API mocks and permission/schema tests | PARTIAL — fine-grained scope contracts and secure storage; actual Panel version/scopes not live-verified |
| Config Profile inspector | lib/remnawave_config_inspector.py, lib/remnawave_api.py | GET only | Mock Panel tests | WORKING as a read-only code path; live Panel contract NOT_VERIFIED |
| Network adapter | modules/03-network-adapter.sh | No Panel/Node mutation; operator instructions and read-only GET inspection | Parser/contract fixtures | PARTIAL / MANUAL_REQUIRED |
| Client Whitelist | lib/routing/client_protection.py, whitelist/api.py, whitelist/dlc.py, client_whitelist_lifecycle.py | Generated artifact, Panel subscription templates and local lifecycle state | Whitelist API/renderers, lifecycle and filesystem fixtures | PARTIAL — implementation exists; live multi-template/host/format delivery not accepted |
| Domain/DLC source data | lib/routing/dlc.py, domain_sources.py, source_provider.py | Local pinned checkout, private overrides and generated artifact | Local Git/filesystem/config tests | WORKING for local generation/validation; live Panel apply is separate |
| Source provider transaction | lib/routing/source_provider_transaction.py | Two private selection/override files and journal | Filesystem/fault-injection tests | WORKING in local transaction fixtures; system-wide runtime remains NOT_VERIFIED |
| Source intelligence | lib/routing/source_intelligence/* | Read-only snapshots and reports | Unit/local-source tests | WORKING as read-only layer; does not apply or replace routing control plane |
| Scheduled source update | lib/routing/source_auto_update.py | systemd service/timer, local sources/generated artifact; Panel sync only when Whitelist already ACTIVE | Fake systemd, filesystem and lock tests | PARTIAL — scheduling code exists, external IP sources are not signed/pinned; live timer acceptance NOT_RUN |
| Xray Server RU Guard | lib/routing/server_guard.py | Remnawave Config Profile PATCH plus private backup | Mock Panel, schema, rollback/CAS tests | PARTIAL — strong code-level preview/apply/read-back flow; live Node reload and traffic blocking NOT_VERIFIED |
| nftables RU Guard | lib/routing/nft_guard.py | IPv4 nft table, persistent rules file, ifup hook, backups | Mocked nft runner, private filesystem/fault injection | PARTIAL — IPv4 implementation only; live network namespace/host enforcement NOT_VERIFIED |
| Extended+ orchestration | modules/12-routing-protection.sh, extended-plus journal | Applies Client Whitelist, Xray Guard, nftables Guard sequentially | TTY/fault-injection orchestration tests | PARTIAL — each component is separate; earlier applies can remain if a later component fails |
| HAProxy adapter | modules/05-haproxy.sh, lib/haproxy_bootstrap_manager.py | MTProxyL-managed config, HAProxy systemd reload, backups | Real HAProxy config/protocol fixtures and fake command tests | PARTIAL — adapter only, requires MTProxyL and manual Xray readiness |
| Temporary SNI bootstrap | modules/13-haproxy-bootstrap.sh, module 14 disable | Marked listener block, guard flags, systemd reload | Config/ownership/fault tests | PARTIAL — temporary ingress lifecycle exists; final public 443 cutover and client IP preservation NOT_VERIFIED |
| MTProxyL/Telemt | modules/04-mtproxyl.sh, scripts/mtproxyl* | Upstream install/update and systemd services | Pinned installer/parser/offline-render tests | PARTIAL — install path exists, live client traffic and rollback NOT_VERIFIED |
| WARP/MASQUE | modules/08-warp-masque.sh, lib/warp_masque.py | Cloudflare device registration, Xray outbound and Panel Config Profile | Mock HTTP/Panel, journal/read-back tests | PARTIAL — apply code exists; live Cloudflare registration and Node egress NOT_VERIFIED |
| Remnawave user migration | modules/09-remnawave-user-migration.sh, lib/remnawave-users.sh | Reads source DB, creates target users via API, writes migration journal | Fake DB/HTTP/PTy migration tests | PARTIAL — migrates user records only, not complete related operational history |
| System overview | lib/system_overview.py | Read-only snapshot | Mocked commands and schema fixtures | PARTIAL — v1 explicitly reports overall UNKNOWN and warns protection is not enforcement |
| Profile-aware acceptance | checks/profile-acceptance.sh, checks/profile_acceptance.py | Read-only Docker/container/domain and optional protection-state inspection | Profile acceptance fixtures and fast CI | PARTIAL — Standard may PASS local checks; Extended/Extended+/Cascade Exit are permanently NOT_READY because the checker unconditionally adds MANUAL_REQUIRED and has no evidence input; not traffic/reboot acceptance |
| Project backup | modules/07-backup.sh, lib/backup_archive.py, backup_operation_journal.py | File archive and journal | Archive/fault-injection tests | PARTIAL — config/application files only, not DB/volumes/certificates/full VPS |
| Restore Apply | modules/07-backup.sh restore_backup | No mutation; validates then exits fail-closed | Tests assert no destination files changed | DISABLED |
| Component uninstall | modules/09-uninstall-components.sh | No mutation; exits before service/path deletion | Shell contract tests | DISABLED — resource ownership is not yet proven |
| Self-remove checkout | modules/10-uninstall-self.sh | Removes only project paths after explicit confirmation | Path/mount boundary tests | PARTIAL — not a component/stack removal or full VPS cleanup |
| JSON settings package | lib/configuration/* | Strict settings file and allowlisted env export | Parser/writer/schema tests | NOT_INTEGRATED — not consumed by normal installer path |

### 3.1 External dependency boundaries

- eGamesAPI is the actual Panel + local Node installation source for the standard/extended/extended-plus and exit profiles. The installer pins an upstream source revision for the selected installation path, but canonical image tags and fallback downloads are not all controlled by one immutable dependency lock.
- MTProxyL/Telemt installation is a separate optional upstream path. It must not be confused with the Remnawave server inbound or the A→B Shadowsocks bridge.
- Docker daemon/container state is checked by several components; the tests mostly use controlled fixtures/fake commands, except protocol-level HAProxy/Xray receiver tests.
- Remnawave API writes target Panel Config Profiles, subscription templates, subscription settings or user creation depending on module. Successful local JSON/test fixtures are not a live installed Panel version matrix.
- systemd and nftables code is available only on a real Linux host. The test suite can fake runners; it cannot establish that the actual VPS kernel, unit policy or firewall remains reachable after applying a rule set.

## 4. User Journey Matrix

| User scenario | Component chain | Implementation | Automated tests | Runtime proof | Overall |
|---|---|---|---|---|---|
| Fresh install, default bootstrap | install.sh → Git clone/ref → installer/main.sh → profile → modules | Real | Shell + pseudo-terminal + source-contract tests | NOT_RUN on disposable VM | PARTIAL / BLOCKED for production |
| Fresh install, Standard | preflight → system → eGamesAPI Panel+Node → optional API → validate | Real | Installer and Docker contract fixtures | NOT_RUN; combined topology is upstream not recommended for production | PARTIAL |
| Post-install profile acceptance | checks/profile-acceptance.sh → check_docker/check_domains/check_protection + optional proxy lifecycle evidence | Candidate #73 adds read-only manager/loopback evidence | Profile acceptance fixtures pending exact-head CI | NOT_RUN on disposable VM; canonical remains unconditional MANUAL_REQUIRED; PR #73 candidate maps absent optional proxy to SKIPPED and requires ACTIVE SNI + live Xray listener when installed | PARTIAL / CANDIDATE |
| Fresh install, Extended+ | Standard + proxy stack + required API + three protection applies | Real staged flow | TTY orchestration/fault tests | NOT_RUN; real Panel/Node/nftables behavior unavailable | PARTIAL / BLOCKED |
| First-time Extended proxy-stack | profile dispatcher → modules/15-proxy-stack.sh → Network Adapter → MTProxyL bootstrap → deferred SNI manager | PR #73 candidate catches adapter exit 12, permits the separate MTProto bootstrap on temporary TCP/24443 with WEB disabled, and keeps SNI/HAProxy ingress OFF until typed READY + live Xray preflight | New mocked ordering fixture and profile acceptance tests; exact-head CI pending | Disposable VM, live loopback/SNI/client traffic and rollback NOT_RUN | CANDIDATE / NOT_RUNTIME_ACCEPTED |
| Configure shell settings | ports/services/domains.env → lib/config.sh | Real | Config and shell tests | NOT_RUN on target host | PARTIAL |
| Configure JSON settings | settings.json → configuration loader/schema/writer | Standalone implementation | Schema/loader/writer tests | Not wired into main installer | NOT_INTEGRATED |
| View server status | manage.sh → management-cli → system.overview.inspect | Real read-only | Mocked inspectors | Depends on actual host; v1 overall status is UNKNOWN | PARTIAL |
| View API credentials/Config Profiles | shared API token → API helper → GET | Real read-only/setup | Mock Panel/scopes tests | Live Panel NOT_VERIFIED | PARTIAL |
| Generate Client Whitelist | pinned DLC checkout + manual lists + RU overlap → local artifact/manifest | Real | Unit and local Git/filesystem tests | Local generation can be run on host; no production traffic proof | WORKING local-only |
| Apply Client Whitelist | preview → Panel reads → delivery plan → PATCH templates → read-back/compensation → lifecycle record | Real | Mock Panel/filesystem tests | Live Panel/Nodes/subscription delivery NOT_RUN | PARTIAL |
| Change domain/DLC provider | provider config → resolve ref → private checkout → manifest validation | Real | Local Git fixtures | External GitHub provider connectivity NOT_RUN | PARTIAL |
| Scheduled routing refresh | configure → generated systemd timer → clone/download/validate → pending review/approve/rollback → optionally sync active Whitelist | Real code | Mock systemd, download and lock fixtures | Disposable systemd VM NOT_RUN; external sources unsigned/unpinned | PARTIAL |
| Apply Xray Server Guard | Config Profile GET → build plan → backup → typed APPLY → PATCH → read-back → rollback on failure | Real code | Mock Panel/rollback fixtures | Live Panel/Node reload and traffic NOT_RUN | PARTIAL |
| Apply nftables Guard | zone parse → owned-table discovery → backup → nft -c → optional namespace probe → apply → read-back/rollback | Real code | Mock nft runner/fault injection | Live kernel/firewall lockout safety NOT_RUN | PARTIAL |
| Disable/restore nftables Guard | ownership/handle/CAS check → backup → delete/restore → read-back/rollback | Real code in canonical | Filesystem/nft fixtures | Live host reboot/traffic acceptance NOT_RUN | PARTIAL |
| Configure cascade A→B | A profile + B profile + eGamesAPI Server Routing workflow + UFW rules | Some helpers and adapters | Mock/contract tests | Two-node cross-VPS run NOT_RUN | PARTIAL / MANUAL_REQUIRED |
| Enable MTProxyL SNI bootstrap | manual Xray loopback inbound + Node reload → typed READY → HAProxy temporary listener → read-back | Real guarded path | HAProxy config/protocol fixtures | Live PROXY header/client IP/Node runtime NOT_RUN | PARTIAL |
| Cut public 443 over to HAProxy | stop public Xray inbound → free port → controlled HAProxy adapter | Guarded code and manual process | Config/readiness fixtures | Real user traffic NOT_RUN | NOT_VERIFIED |
| WARP/MASQUE | Cloudflare registration → API → Config Profile preview/apply → read-back/rollback | Real code | Mock Cloudflare/Panel tests | Live device and egress NOT_RUN | PARTIAL |
| Migrate Remnawave users | source DB read → full payload preflight → target lookup → explicit create → mapping journal | Real limited migration | Fake DB/API/PTy tests | Different real Panels NOT_RUN | PARTIAL |
| Migrate related traffic/HWID/history | DB audit/aggregation and target user/Node matching | Audit exists; write path absent | Audit fixtures | NOT_RUN | NOT_IMPLEMENTED |
| Create/list/validate backup | collect configured paths → plan confirm → archive/journal → hash/read-back | Real | Archive safety/fault-injection tests | Real files can be archived; no full-host recovery proof | PARTIAL |
| Restore | CLI validates archive then explicit failure | Disabled | No-write assertion | NOT_RUN by design | DISABLED |
| Remove installed components | ownership discovery | Explicit fail-closed | Contract tests | No deletion performed | DISABLED |
| Remove project checkout only | exact path verification + TTY/DELETE confirmation | Real limited path | Mount/path checks | Runtime NOT_RUN | PARTIAL |

## 5. End-to-End Findings

### E2E-01 — Default bootstrap does not deploy canonical Integration

Evidence:
- GitHub default branch: main, commit 1d32629310802c770547aa352c16e7908cff7378.
- Canonical Integration: feature/mtproxyl-haproxy-nginx-inspector, commit b64b89dbf2c6aef7646f98dc8784cd0ed06887d9.
- Compare: diverged, 4,308 commits ahead / 3 behind, 300 changed files, merge base cae98947e6f8f19dc8422a3dd7cfa818a0922226.
- install.sh sets REPO_REF from SD_GIT_REF, default main. It does not choose the canonical Integration branch.

User impact: a user following the simple bootstrap without an explicit release ref receives main, not the current Integration candidate audited here. Main and canonical are not interchangeable. The canonical branch also remains an unmerged integration candidate rather than a release.

Required resolution: define a release channel (tag or release branch), pin the tested commit, publish its compatibility/acceptance status, and change default bootstrap only as part of a separately reviewed release. Do not point production bootstrap at an unaccepted feature branch.

### E2E-02 — All profiles that install Remnawave services use combined Panel + local Node

Evidence:
- profiles/remnawave-standard/profile.sh, remnawave-extended/profile.sh, remnawave-extended-plus/profile.sh and profiles/remnawave-cascade/exit-panel.sh include the eGamesAPI Remnawave stage.
- modules/02-remnawave.sh invokes the combined Panel + Node eGamesAPI installation mode and explicitly asks the operator to accept its single-host limitation.
- The profile description and upstream installer warning state this combined mode is not recommended for production.

User impact: the default product path is not a production-recommended separate Panel/Node topology. The cascade Exit still combines Panel and local Node on B. There is no audited Panel-only/Node-only profile path in canonical.

Required resolution: support the upstream-recommended Panel-only and Node-only deployment modes, or document and validate a specific supported topology with explicit risk acceptance. Until then, standard/extended/extended-plus should be treated as test/single-host paths, not a production topology recommendation.

### E2E-03 — Cascade A is host preparation, not an end-to-end Entry deployment

Evidence:
- profiles/remnawave-cascade/entry.sh contains preflight, backup, system preparation and validation stages.
- modules/03-network-adapter.sh explicitly does not mutate Config Profiles. It prints a manual Xray inbound/PROXY protocol procedure, may run a GET-only Config Profile inspector, and exits with MANUAL_REQUIRED.
- README and modules state that bridge config wizard saves local settings only. Live eGamesAPI Server Routing still creates inbound/outbound, routing, service user/squad and UFW rules separately.

User impact: users can prepare A and B hosts, but the installer does not complete the Node registration, VLESS/XHTTP inbound, A→B outbound/routing or source-restricted firewall lifecycle. A configured SS_BRIDGE_ENABLED flag is not proof that the bridge exists.

Required resolution: a pinned and acceptance-tested two-node runner with preflight on both hosts, explicit creation/teardown checkpoints, source-address firewall validation, live routing read-back and cross-host traffic tests.

### E2E-04 — Historical HAProxy ingress first-install gate; PR #73 adds deferred continuation (runtime not accepted)

Evidence:
- `modules/03-network-adapter.sh` prints detailed manual Config Profile instructions, optionally performs a GET-only Config Profile inspection, does not mutate the Panel or restart the Node, and in normal run mode always exits 12. The exit is unconditional; it is not cleared after the operator has completed the steps externally.
- On canonical HEAD `987dc294...`, `modules/15-proxy-stack.sh` invokes the adapter before clean MTProxyL bootstrap and exits 12 before `modules/04-mtproxyl.sh`. PR #73 candidate changes this ordering: exit 12 is treated as a deferred SNI hand-off so the reviewed MTProxyL installer can run.
- `modules/15-proxy-stack.sh` defaults `MTPROXYL_INSTALLER_LOCAL` to the repository's reviewed wrapper, validates it, and then invokes the adapter. In normal run mode, leaving that environment variable unset does not skip the stage. Only a complete pre-existing MTProxyL CLI/settings/HAProxy binary/config footprint bypasses the first-install adapter gate and may resume custom-config/SNI bootstrap; a partial footprint fails closed.
- The profile dispatcher records an overall proxy stage exit 12 as `MANUAL_REQUIRED`, continues other safe stages and reports that the profile is not fully deployed. The adapter itself still returns 12 on re-run; SNI completion is through the existing typed lifecycle manager, not by changing the adapter's exit code.
- On canonical HEAD `987dc294...`, `checks/profile_acceptance.py` unconditionally adds `MANUAL_REQUIRED` for Extended, Extended+ and Cascade Exit. PR #73 candidate replaces that unconditional result with read-only checks: absent optional proxy footprint is `SKIPPED`; an installed stack must show manager `ACTIVE`, both PROXY flags, HAProxy systemd/listener identity and a live loopback Xray listener.
- `modules/05-haproxy.sh` expects MTProxyL-managed configuration/service and a dedicated loopback Xray inbound configured with PROXY-protocol acceptance.
- `modules/13/14` manage only a marked temporary SNI bootstrap listener; they do not complete final public :443 cutover automatically. Client-IP preservation is not proven end-to-end.

User impact on canonical: a clean Extended/Extended+/Cascade Exit profile stage stopped before MTProxyL bootstrap, and acceptance could not distinguish an absent optional proxy stack from an incomplete hand-off. PR #73 candidate permits the upstream MTProxyL bootstrap (which starts its independent MTProto engine on temporary TCP/24443 with WEB disabled) while keeping Remnawave SNI/HAProxy ingress OFF until Xray loopback is live. It then uses persisted SNI manager state and live listener read-back. This remains a candidate pending exact-head CI and disposable-VM acceptance; a GET-only Config Profile preview is not a Node rollout or listener read-back.

Candidate resolution in PR #73: retain adapter exit 12 as an explicit manual hand-off, allow independent MTProto bootstrap on :24443, and leave the Remnawave SNI/HAProxy ingress OFF until the existing typed READY flow and live Xray preflight pass. Profile acceptance consumes the lifecycle manager's persisted ACTIVE state and a read-only live loopback process check. Remaining acceptance: exact-head Push/PR CI, then disposable Panel/Node VM tests for Node rollout, loopback ownership, PROXY behavior, TLS/SNI routing, external client-IP preservation, public 443 ownership, restart persistence and rollback.

### E2E-05 — Extended+ protection is sequential, not one atomic apply

Evidence:
- modules/12-routing-protection.sh previews Client Whitelist, Xray Server Guard and nftables Guard before mutation.
- It then calls the three independent apply commands in order and records a durable Extended+ execution journal.
- Each component has its own backup/read-back/rollback. The orchestrator does not implement one cross-system atomic transaction that automatically reverts earlier committed applies when a later component fails.

User impact: a failure at Xray or nftables stage can leave a previously applied Client Whitelist active. The journal/recovery state is important, but the operator must inspect and reconcile each component; this is not all-or-nothing enablement.

Required resolution: either implement a tested cross-component compensating plan or present the UI and runbook as a staged partial-apply process with exact recovery instructions and explicit per-component states. Do not label a partial sequence fully applied.

### E2E-06 — Installer validation is diagnostic; profile acceptance is a limited read-only post-install gate

Evidence:
- modules/06-validation.sh runs domains and ports checks, then checks/services.sh.
- Without SD_STRICT_SERVICE_ACCEPTANCE=1 it runs non-authoritative diagnostics and prints that this is not strict service or runtime acceptance.
- Strict checks require a caller-supplied SD_REQUIRED_SERVICES list; no service set is automatically inferred.
- checks/services.sh diagnostic mode checks only selected XRAY_SERVICE_HINT and HAPROXY_SERVICE values; it does not declare the entire Remnawave/Node stack healthy.
- Canonical also contains checks/profile-acceptance.sh → checks/profile_acceptance.py, a read-only profile-aware check. Standard checks six expected eGamesAPI containers running, DB/Redis/Panel health and Panel/Subscription/Node DNS. Cascade Entry checks only required host tools.
- On canonical HEAD `987dc294...`, the checker unconditionally adds `MANUAL_REQUIRED`. PR #73 candidate now uses a read-only proxy lifecycle check; an absent optional proxy footprint is `SKIPPED`, while partial/inactive state is `NOT_READY` and an installed stack passes only with manager `ACTIVE`, both PROXY flags and the live Xray loopback listener. Extended+ still separately inspects local Routing & Protection prerequisites/journal.
- The helper `modules/03-network-adapter.sh` likewise exits 12 in normal run mode regardless of the live hand-off state; it is guidance plus optional GET-only inspection, not an acceptance mechanism.
- The checker does not mutate state or prove live client traffic, external API reachability, reboot persistence, public ingress or A→B routing.

User impact: the installer can complete with warnings, while the separate acceptance command provides a more specific but still bounded post-install report. Neither command certifies the entire stack or real traffic.

Required resolution: keep the profile-aware check as the default read-only post-install checkpoint, then add separately accepted Panel/API/Node/listener/traffic/reboot probes rather than treating local readiness as full runtime acceptance.

### E2E-07 — Two configuration contracts exist

Evidence:
- lib/config.sh sources config/ports.env, config/services.env and config/domains.env.
- lib/configuration/loader.py, schema.py, writer.py and cli.py implement a strict JSON settings document and allowlisted environment export.
- The main install and management paths inspected use lib/config.sh rather than the JSON settings loader.

User impact: JSON schema changes do not automatically change the settings consumed by the installer. Defaults/validation can diverge between shell variables and JSON schema.

Required resolution: choose one canonical settings contract and migrate through a single adapter with compatibility tests. Until then, document JSON settings package as not integrated.

### E2E-08 — System overview is deliberately partial

Evidence:
- lib/system_overview.py probes host/systemd, Docker/Compose, known Remnawave containers, HAProxy bootstrap, MTProxyL runtime, protection readiness and Ownership ledger.
- Overall snapshot reports status UNKNOWN and warns that v1 is partial.
- Protection component explicitly warns that readiness is not proof of enforced protection.

User impact: the overview can help diagnose, but it is not an authoritative Ready/Healthy certificate. Valid ledger state does not prove live resource state; protection sources/artifacts do not prove rules are enforced.

Required resolution: versioned acceptance contract, explicit known topology, per-component freshness and evidence, aggregate status rules, and tests for missing/unknown components. Preserve UNKNOWN when the provider cannot prove state.

### E2E-09 — Remnawave user migration is not a complete Panel migration

Evidence:
- lib/remnawave-users.sh exports source users from the source database, validates all user payloads, reconciles target user identities and creates missing target users via API after explicit confirmation.
- It writes a local mapping journal and stops when the target reports a creation without a usable ID or when journal publication fails.
- The script explicitly lists untransferred fields: accumulated traffic, HWID fingerprints, node/subscription history, external squads and node IDs.
- The related-data audit reads table counts and matches users/Nodes but states that it does not modify target DB, does not verify target HWID/history conflicts and does not check target accumulated counters.

User impact: it is a limited account creation/import tool. It must not be marketed as a complete migration of an existing Panel/Node or historical usage.

Required resolution: keep the current narrow user-create workflow; separate related-data migrations into explicitly scoped, schema-versioned and reversible work packages. Do not attempt direct target DB writes without a dedicated compatibility/restore acceptance.

### E2E-10 — Backup success is not restore readiness

Evidence:
- modules/07-backup.sh creates a private archive of configured application/config paths, re-validates the plan after confirmation, journals operations, publishes create-only and verifies final hash/path.
- The backup explicitly excludes Docker volumes, PostgreSQL/Valkey data, /etc/letsencrypt, firewall state and full VPS disk.
- restore_backup validates the archive and then exits with “Restore is temporarily disabled”; no files are changed.
- Component uninstall similarly fails closed because resource ownership cannot be proven.

User impact: project archives are useful configuration snapshots only. They are not a complete server recovery point and cannot be applied through the project CLI.

Required resolution: continue using provider snapshots and separate DB/volume backups. Do not enable Restore Apply until its transactional and disposable-host hard-reset acceptance is complete.

## 6. Security Assessment

### Positive code-level controls

- The interactive TUI requires root and a TTY; destructive/mutating operations use explicit confirmations.
- The non-interactive management CLI is intentionally read-only.
- Remnawave API token storage uses a private state directory/file and endpoint-specific scope contracts, with wildcard fallback rejected.
- Server Guard writes a private backup, re-reads the selected Config Profile before PATCH, verifies read-back and has compensating rollback logic.
- nftables Guard owns a named table, snapshots previous state, runs nft -c before apply, checks ownership/handles, uses CAS/fingerprint checks and preserves unrelated tables.
- Client Whitelist/source provider code uses candidate/manifest fingerprints, private journals, deterministic locks, before/after hashes and recovery-required states.
- Backup archive validator rejects path traversal, unsafe links, special files, privileged bits and entries outside allowlisted roots.
- Component uninstall is disabled rather than guessing ownership.
- Self-removal has a narrower path/mountpoint boundary and does not stop or remove installed services/containers.

### Material security limitations

1. **No production-released dependency trust root.** Canonical still uses eGamesAPI combined setup and mutable Docker/dependency paths. PR #71 adds an OCI digest resolver and runtime read-back gate but remains unmerged; it is a scoped eGamesAPI installation path, not general Git/archive/APT/Telemt dependency closure.
2. **No complete supported Panel/Node topology.** All built-in profiles that install Remnawave services (Standard, Extended, Extended+ and Cascade Exit) use the combined Panel+local Node eGamesAPI mode, explicitly warned against for production by the upstream path. Cascade Entry A is host preparation only and does not install Panel or Node.
3. **IPv6 firewall coverage is not equivalent to IPv4.** lib/routing/nft_guard.py describes itself as a transactional IPv4 RU Guard. Do not claim that nftables Guard blocks IPv6 traffic. Validate IPv6 policy separately; any IPv6 Xray rule is not a substitute for IPv6 host firewall enforcement.
4. **No live firewall lockout acceptance.** nft -c and mocked runner tests do not prove the current provider network policy, SSH management path or reboot persistence.
5. **No live Panel scope/version acceptance.** Token and endpoint contracts are tested with fixtures; actual Panel version, route scope catalogue and Node behavior remain unverified.
6. **No public listener or client-IP acceptance.** Config parse and fake receiver tests do not prove actual client IP preservation through the deployed HAProxy → Xray/Panel path.
7. **No production secrets should enter the repository.** Domain/service .env files, private API token files, device registration values and certificates must remain local/private.

### Security decision

Code-level safety posture is intentionally fail-closed in several high-risk areas, but production security is NOT_VERIFIED until a clean disposable host passes install, API, listener, firewall, reboot and recovery acceptance. The absence of a successful production attack or outage is not evidence that these gates have passed.

## 7. Reliability and Recovery Assessment

| Area | Current mechanism | Remaining limitation |
|---|---|---|
| Installer re-entry | eGamesAPI footprint/state guard | Partial install is not automatically repaired; rerun blocks rather than repairing. |
| Client Whitelist | Preview/delivery fingerprints, ordered locks, private journal and rollback | Panel multi-resource mutation is not a true atomic Panel transaction; live API behavior NOT_RUN. PR #70 contains additional recovery drift fix but is not canonical. |
| Source provider | Two-file deterministic lock, journal and before/after SHA recovery | Local filesystem regression evidence; external/manual edits and actual runtime state still need VM acceptance. |
| Source auto-update | Candidate staging, pending review thresholds, promotion/rollback, systemd scheduling | RU-zone sources are fetched over HTTPS and validated by parser/count/hash but do not have signed snapshot metadata; Panel sync when Whitelist is active is a separate write stage. |
| Xray Server Guard | Config Profile backup, fingerprint checks, PATCH read-back, compensation | Node must actually load/redeploy profile; not proven by a successful Panel PATCH. |
| nftables Guard | Preflight, named table, backups, ownership/handle checks, compensation | IPv4 only; host/kernel and remote connectivity acceptance absent. |
| Extended+ orchestration | Durable phase journal | Three component applies are sequential; earlier component may remain applied after later failure. |
| HAProxy | Candidate config, syntax validation, backup, service reload, rollback | Upstream service and actual traffic/client IP remain unverified. |
| WARP/MASQUE | Journal, Panel PATCH/read-back and compensation | Device registration/real egress and Node version compatibility not live-tested. |
| User migration | Complete payload preflight, existing-user comparison, create-only API, local journal | Partial user creations remain on target after failure; no automatic deletion rollback, by design. Related data/history is not migrated. |
| Backup | Create-only archive publication, operation journal, digest/read-back | No Docker volumes/database/certs/firewall/full disk; Restore disabled. |
| Component removal | Fail-closed | Not available until resource ownership/adoption is proven. |

## 8. PR and Branch Assessment

### Current PRs

| PR | State / branch | Contribution | Product assessment | Action |
|---|---|---|---|---|
| #70 | OPEN / Draft — reconcile/ownership-whitelist-lifecycle-2026-12-22 | Ownership lifecycle, Client Whitelist transaction, Extended+ journal/source lifecycle fixes | Important code, but base metadata is stale, 7 commits behind canonical, mergeable=false, required VM-01…VM-08 and joint acceptance NOT_RUN; latest Code Review still RUNNING and Security review has no result | Keep separate; reconcile against a current canonical merge base only after review and VM acceptance |
| #71 | OPEN / Draft — feature/aud06-egamesapi-digest-admission-2026-12-23 | OCI digest resolver and eGamesAPI dependency admission/runtime image provenance | Exact-head CI and Code Review pass; Security review, live registry/Docker read-back and disposable VM NOT_RUN | Keep separate; do not merge on fixture CI alone |
| #72 | OPEN / Draft — docs/product-readiness-audit-2026-12-23 | Product Readiness Audit, Operational Guide and documentation indexes | Four documentation-only files; based on canonical HEAD, exact Push and PR CI pass, five Codex documentation findings answered/resolved; final exact-head Code Review still RUNNING at audit snapshot | Keep docs-only; Ready/merge after current review completes, then verify canonical and post-merge CI |

### Relevant historical PRs

| PR | Live state | Result / meaning |
|---|---|---|
| #15 | Closed without merge | Config Profile picker/installer menu stack; its old branch is no longer present in the current branch list. Do not revive without comparing unique commits to canonical. |
| #32 | Closed / merged | Backup/Restore transaction audit and keeping Restore disabled. Merge SHA 73000da723a5c9ae449f259f6ec5e33139f90ce6. Restore remains disabled by explicit design. |
| #35 | Closed without merge | Ownership lifecycle source branch; its commits are incorporated in PR #70 candidate, not canonical. Preserve source branch until #70 integrated and ancestry verified. |
| #36 | Closed without merge | Client Whitelist lifecycle source branch; commits are incorporated in PR #70 candidate, not canonical. Preserve source branch until #70 integrated. |
| #56 | Closed / merged | Documentation checkpoint; merge SHA 5df3d9ffbc8de20509f4383138f6eaee20bb4fec. |
| #57 | Closed / merged into PR #36 branch | Sidecar/provenance work; not by itself proof of canonical integration because #36 was closed unmerged. |
| #58 | Closed / merged into the #57/#36 stack | Recovery lock/idempotency work; canonical integration depends on #36/#70, not its own closed state. |
| #59 | Closed / merged into installer-menu branch | Config Profile validation work; original stack #15 was closed without merge. Audit the canonical implementation before deciding whether any unique behavior remains. |
| #67 | Closed / merged | Durable Extended+ execution journal; merge SHA d56a18eed5fb8d989cc39cb28cee8e00d61026fb. |
| #68 | Closed / merged | nftables Guard disable/restore hardening; merge SHA 4a9c82c5d77892058ce62302c63826c28d94bcf2. |
| #69 | Closed / merged | Read-only Config Profile readiness inspection; merge SHA fd20e82d9c4c3113288413d65ba59bbdc16f8645. |

### Branch assessment

Current remote branch list has 11 branches, including the new docs-only branch for PR #72. No branch is approved for deletion by this audit.

**Preserve:**
- feature/mtproxyl-haproxy-nginx-inspector — canonical Integration.
- main — GitHub default branch; diverged from canonical, but is the current bootstrap default.
- reconcile/ownership-whitelist-lifecycle-2026-12-22 — open PR #70.
- feature/aud06-egamesapi-digest-admission-2026-12-23 — open PR #71.
- feature/ownership-provenance-lifecycle — unique Ownership source commits used by #70.
- feature/client-whitelist-transaction-lifecycle — unique Client Whitelist source commits used by #70.
- work/aud06-final-security-hardening-20261223 and work/aud06-readback-hardening-20261223 — PR #71 workstream history until merge/reconciliation audit.
- docs/product-readiness-audit-2026-12-23 — open documentation PR #72; preserve until merged and post-merge verified.

**Requires further audit:**
- feature/remnawave-user-migration — 88 commits on that branch not contained in canonical in the current comparison. It is not safe to delete just because PR history is old.
- fix/warp-local-panel-api — 22 commits not contained in canonical in the current comparison. It requires a path/commit diff audit before cleanup.

**Safe to delete:** none identified. A merged PR is not by itself sufficient proof that its source branch has no downstream or stack dependency.

### PR dependency order

1. Complete PR #71 independent Security Review and live disposable VM + Docker/registry acceptance. Its Code Review and exact Push/PR CI have passed.
2. Reconcile PR #70 base against the then-current canonical in a new merge/reconciliation commit. Preserve the three actual overlap paths: docs/07_repository_audit/REFACTORING_ROADMAP.md, tests/ci-fast.sh and tests/test-manifest.json. A three-way merge is required.
3. Complete PR #70 Security Review and VM-01…VM-08 plus joint Ownership/Client Whitelist acceptance.
4. Only then merge each workstream and verify exact canonical HEAD/Actions.
5. After canonical ancestry is checked, consider removing the original #35/#36 source branches and superseded work branches.

## 9. Minimum Usable Product (MUP)

### 9.1 MUP-Evaluation — disposable-host evaluation profile

This is the smallest sensible test/evaluation slice:

- Use a fresh disposable Debian/Ubuntu VM and an explicitly selected immutable candidate commit.
- Run read-only preflight and record expected host/DNS/port state.
- Install one Standard single-host profile only after accepting the eGamesAPI combined Panel+Node limitation.
- Run `checks/profile-acceptance.sh --profile remnawave-standard` and preserve its JSON output; treat only its implemented checks as local acceptance evidence.
- Separately confirm Panel API access, Node Online status and listener ownership.
- Configure the shared API token only if the selected features require it.
- Do not enable public :443 cutover, A→B bridge, nftables Guard or automatic source update in the first acceptance pass.
- Exercise management read-only commands, backup create/list/validate and one guarded write with an independent rollback proof.
- Use provider snapshots and separate database/volume backup; do not depend on project Restore.

MUP-Evaluation can prove the software can be evaluated on a disposable host. It is not a production recommendation.

### 9.2 MUP-Production — minimum safe production slice

The production MUP is **not achieved**. Before it can be declared:

1. Publish one reviewed release ref and make bootstrap install that exact tested release by default.
2. Provide a production-supported Panel/Node deployment topology; do not rely on the combined eGamesAPI mode without explicit acceptance and upstream support.
3. Pass fresh VM install with Docker/container, API, Node, service/listener and reboot checks.
4. Have one supported ingress topology with a proven rollback before public listener cutover.
5. Keep Extended+ Guard features opt-in until separate Xray and nftables runtime acceptance is completed.
6. Use provider snapshot/database/volume backup. Project Restore can remain disabled if operators have a documented external recovery procedure for the initial MUP.
7. Document manual hand-offs and provide truthful post-operation read-back. A UI “Done” must not be interpreted as runtime Ready unless the provider verified it.

### 9.3 Explicit exclusions from the first MUP

Defer:
- A→B geographic routing and Shadowsocks bridge.
- Public :443 cutover and advanced SNI routing.
- WARP/MASQUE.
- scheduled auto-update of external routing data.
- full related-data migration of historical traffic/HWID/subscription history.
- Restore Apply and automated component removal.
- general APT/Git/archive dependency lock completion.

These are not required to prove a minimal single-host deployment if the production topology is otherwise resolved and the operator uses external backups.

## 10. Critical Backlog

Effort: S = small, M = medium, L = large. Acceptance criteria are deliberately outcome-based; fixture-only PASS is not a runtime PASS.

| ID | Priority | Problem / evidence / impact | Required fix / files | Tests and dependencies | Acceptance / effort |
|---|---|---|---|---|---|
| PRD-01 | P0 | No released install ref. main is default; canonical is 4,308 commits ahead and 3 behind, 300 changed files. Users can bootstrap a different code line than the audited candidate. | Establish release branch/tag and exact commit; decide promotion policy; update install.sh default only with approved release. | Exact-ref bootstrap tests, checksum/SBOM/provenance and clean-host VM. | A clean host installs the same immutable release SHA documented to users; rollback to prior release works. L |
| PRD-02 | P0 | All profiles that install Remnawave services (Standard, Extended, Extended+ and Cascade Exit) route through combined Panel+local Node eGamesAPI mode, explicitly not recommended for production; Cascade Entry is host preparation only. | Add separate supported Panel-only/Node-only flows or validate a production-supported topology; profile stage definitions and modules/02-remnawave.sh. | Upstream version matrix, API/Node tests, clean Ubuntu VM. | Panel and Node deploy independently with correct API/Node registration and recovery. L |
| PRD-03 | P0 | No real fresh-install VM acceptance for canonical candidate. CI is offline/fixture and protocol tests, not the entire install. | Prepare reproducible Ubuntu 24.04 runner/runbook and perform the full first-install path on disposable host. | VM image pin, expected service/container inventory, API checks, reboot test. | Evidence bundle contains exact SHA, OS, Docker versions, container state, API, Node, listeners, logs and rollback proof. L |
| PRD-04 | P1 | Bootstrap source provenance is not comprehensive: PR #71 AUD-06 managed eGamesAPI OCI digest admission and post-install image read-back is now merged at `987dc294...`, but global Git/archive/APT and all other acquisition paths are not yet pinned. | Extend source/package inventory beyond the managed eGamesAPI path to Git/archive, signed APT metadata and Telemt. | Resolver fixtures, offline lock validation, live registry pulls and VM install/read-back. | Every required runtime image/source has a locked identity and actual installed digest/package provenance is read back before Ready. L |
| PRD-05 | P1 | Cascade Entry only prepares host; live A→B setup is still separate eGamesAPI workflow/manual. | Build a two-host orchestrator/runbook with idempotent phases and ownership-aware teardown; preserve manual approval points. | Two disposable hosts, firewall source restriction, bridge traffic, failure/recovery tests. | A→B traffic works, route policy verified on both ends, teardown leaves no owned residue. L |
| PRD-06 | P1 | Canonical still has adapter exit 12 and unconditional Extended-family NOT_READY. PR #73 candidate adds safe continuation: upstream MTProto bootstrap may run on TCP/24443 with WEB disabled, while SNI/HAProxy ingress stays OFF until typed READY + live Xray preflight; candidate acceptance checks persisted ACTIVE state and listener ownership. No live PROXY/client-IP proof. | Pass exact-head Push/PR CI; then run disposable Panel/Node + HAProxy VM for fresh install, SNI activation, restart, real client traffic/client-IP preservation, public 443 ownership and rollback. | Profile/TTY regression fixtures; disposable Panel/Node + HAProxy VM; actual remote client and fault-injection rollback. | Clean profile reaches truthful deferred state, SNI is enabled only after verified Xray hand-off, end-user traffic and rollback are proven. L |
| PRD-07 | P1 | Extended+ applies three independent components sequentially; partial apply can leave earlier components active when later one fails. | Either add a tested orchestrator compensation plan or formalize staged component state and recovery UI; update user-facing completion status. | Fault injection at each boundary, repeated run and crash/resume tests; depends on #70 lifecycle. | For each failure position, state is accurately reported and operator has deterministic forward/rollback steps; never display global PASS for partial apply. M/L |
| PRD-08 | P1 | No real Panel/Node API and listener acceptance. Config/Profile code uses mock HTTP/Panel tests. | Create versioned compatibility matrix for supported Panel and run GET/PATCH/read-back plus Node rollout tests. | Disposable Panel/Node, token scopes, template formats, actual subscription rendering. | Every supported Panel version passes API and end-user subscription/client config acceptance. L |
| PRD-09 | P1 | IPv4 nft Guard does not enforce IPv6; the function calls itself IPv4 RU Guard. | Either implement separate IPv6 nft rules with independent policy/state or explicitly exclude IPv6 from advertised protection and validate no IPv6 bypass for the MUP topology. | IPv4/IPv6 packet tests in network namespace and remote VM. | User-visible policy and actual kernel enforcement match for both families or IPv6 is explicitly disabled/unsupported. M |
| PRD-10 | P2 | JSON settings package is not wired to current installer, while shell env config remains active. | Choose one canonical configuration contract; add migration/adapter and remove unused duplicate path after deprecation. | Schema compatibility, import/export roundtrip, installer profile tests. | One source of truth feeds installer, CLI and operations; no setting drift. M |
| PRD-11 | P2 | User migration only creates user records; related traffic/HWID/history/node mapping is audit-only. | Keep account import separate; design explicit related-data migration for each table/version with collision and backup/recovery. | Source/target DB version fixtures and isolated target Panel. | Migration report lists migrated/skipped/unsupported fields; no silent history loss. L |
| PRD-12 | P2 | Non-interactive management CLI has no mutation commands. Operations automation must use TUI or component-specific entrypoints. | Add only selected stable Plan/Apply/Verify CLI commands after action contract/recovery is stable. | Contract, PTY, CLI idempotency and API tests. | Automation can preview, receive plan id, apply exact plan and read back result without bypassing typed approvals. M |
| PRD-13 | P2 | Backup archive excludes DB/volumes/certs/firewall; Restore disabled. | Keep project archive labelled configuration-only; document required provider/database snapshots; complete separate Restore ADR work before enabling. | Hard reset/power loss VM, expected-inode CAS, durable journal, descriptor-relative Apply, rollback. | A disposable host can be hard-reset at every apply phase and recover without overwriting drift. L |
| PRD-14 | P2 | Component uninstall disabled; self-removal deletes only project files. | Complete Ownership ledger/adoption policy and resource-by-resource teardown only after #70 acceptance. | VM service/container/path inventory and foreign-resource preservation tests. | Teardown removes only proven project-owned resources and preserves shared/foreign resources. L |
| PRD-15 | P2 | system.overview.inspect deliberately emits overall UNKNOWN and partial component signals. | Build versioned health contract, freshness windows and complete known topology mapping; keep UNKNOWN on uncertainty. | Unit/fixture + live host probes and fault conditions. | Overview never marks stack Ready when a required service/API/listener is missing or stale. M |
| PRD-16 | P2 | RU-zone external source refresh uses IPdeny and IPVerse without signed snapshot metadata. | Add source identity, snapshot metadata/signature/checksum pin or an operator-approved immutable snapshot process. | Tamper, partial download, stale snapshot, rollback tests. | Downloaded source is provenance checked and review thresholds stop unexpected changes. M |
| PRD-17 | P3 | Docs are extensive but fragmented; old branch names and separate hand-off guides create drift. | Maintain one user-facing operational guide and archive/historical audit notes separately. | Verify every command against CLI parser and test sample output. | New operator can follow a clean supported path without reading architectural history. M |

## 11. Acceptance Plan

### 11.1 Safe offline gates (can run without production)

- ShellCheck, Python compilation and test-manifest validation.
- Fast/static CI and integration/filesystem CI on exact candidate HEAD.
- Installer profile pseudo-terminal tests, including optional and required stage exit semantics.
- Local config/schema tests.
- API contract mocks and payload validation.
- Docker/Compose model fixture validation and immutable image lock parsing.
- Transaction, CAS, rollback, crash-journal and fault-injection tests.
- HAProxy parser/wire protocol fixture and fake Xray PROXY receiver.
- Nftables renderer and nft -c command contract tests with mocked runner.
- Archive validator and Restore no-write boundary tests.
- Review status from independent Code and Security review.

### 11.2 Disposable Ubuntu Server 24.04 acceptance gates

One clean VM per supported installation profile initially; later a second host for cascade.

1. Capture exact OS/kernel, repo SHA, package and Docker/Compose versions.
2. Install bootstrap ref and run read-only preflight.
3. Record DNS and expected ports before mutation.
4. Execute the supported profile with explicit confirmation.
5. Verify every expected container exists, runs and reports expected image identity; inspect Docker health.
6. Verify Panel API, shared token scope, Config Profile list and Node registration/Online status.
7. Verify required systemd services and generated source-update timer state.
8. Verify actual listeners and expected port ownership.
9. Run `checks/profile-acceptance.sh --profile <selected-profile>` and preserve JSON; do not treat NOT_READY/MANUAL_REQUIRED as PASS.
10. Verify routing generation and actual client egress for the selected topology.
10. Exercise only the chosen Client Whitelist/Server Guard/nftables functions after independent previews.
11. Reboot VM and verify persistent Docker/systemd/nftables behavior.
12. Inject one recoverable local failure per transactional subsystem and prove the prior state or RECOVERY_REQUIRED state.
13. Verify archive creation and independent provider snapshot; Restore Apply remains disabled.
14. Collect evidence bundle and sign off the exact tested candidate SHA.

### 11.3 Live external acceptance gates

- Actual Remnawave Panel version and API scope catalogue.
- Actual Node reload and Xray listener read-back.
- Actual subscription generation and a test client.
- Actual HAProxy SNI/PROXY protocol and observed remote client address.
- Actual IPv4 and IPv6 firewall behavior.
- Actual WARP device and egress.
- Two-host A→B bridge and source-restricted firewall.
- Power-loss/hard-reset restore acceptance before any Restore Apply release.

None of these live acceptance gates were performed in this audit.

## 12. Operational Guide Status

The current README is substantial and documents the profile/workstream boundaries, but a new operator still has to combine the README, Extended+ checklist, Cascade guide, Remnawave runtime guide, HAProxy acceptance plan, Client Whitelist guide and component-specific docs. Some sample clone commands refer to historical branch names. This is a material operability gap.

A new consolidated guide is supplied alongside this audit as docs/07_repository_audit/OPERATIONAL_GUIDE.md. It deliberately distinguishes read-only commands, interactive operations and disabled features. It does not mark unverified deployment flows as production instructions.

## 13. Roadmap to Ready to Use

### Phase 0 — Define the product release lane

- Choose a reviewed tag/branch and immutable SHA.
- Decide whether main or a dedicated release branch is the production bootstrap target.
- Keep canonical Integration a development branch until release gates pass.
- Reconcile PR #71 and PR #70 only after their independent reviews and runtime gates.

### Phase 1 — Prove one supported MUP installation

- Resolve the combined Panel+Node production topology.
- Execute clean Ubuntu Server 24.04 fresh install on disposable VM.
- Prove Panel API, Node Online, container health, listeners and reboot.
- Keep optional ingress, WARP, cascade, nftables protection and auto-updates off for first pass.

### Phase 2 — Prove core operational management

- API credentials, Config Profile selection/inspection.
- Backup create/list/validate and independent DB/volume/provider snapshots.
- Client Whitelist preview/apply/read-back and rollback in an isolated Panel.
- Server Guard preview/apply/rollback after live Node acceptance.
- A truthful post-operation overview/status contract.

### Phase 3 — Add networking features one at a time

- Manual Xray loopback/PROXY hand-off and HAProxy bootstrap.
- Public listener cutover only after external client/IP proof and rollback.
- IPv4/IPv6 firewall acceptance.
- WARP/MASQUE and actual Node egress.
- A→B cascade on two disposable hosts.

### Phase 4 — Complete reliability and operations

- Ownership/Client Whitelist VM acceptance and merge PR #70.
- Complete AUD-06/security review and merge PR #71.
- Complete dependency locks beyond current scoped OCI implementation.
- Complete signed routing source snapshot provenance.
- Restore Apply hard-reset matrix, independent Security Review and enablement gate.
- Ownership-aware component removal, then branch cleanup.
- Publish upgrade/rollback and support runbooks, version matrix and release notes.

### Immediate execution order

1. Complete PR #71 Security Review and live acceptance on disposable VM; its Code Review and exact-head CI have passed.
2. Do not merge #71 while its registry/Docker acceptance is absent.
3. Reconcile #70 with the latest canonical head using a merge commit, not a rebase/force-push; preserve all overlap changes.
4. Complete #70 Code/Security review and Ownership VM-01…VM-08 plus joint WL/Ownership acceptance.
5. Use the same first-VM acceptance to decide the true MUP profile. If eGamesAPI combined topology fails production criteria, do not release it as production.
6. Tag/release the exact canonical commit only after the above gates and release-source decision.

## 14. Readiness Metrics

### 14.1 New product readiness model

Scores are evidence-based judgments, not test coverage percentages.

| Direction | Weight | Score | Weighted | Reason |
|---|---:|---:|---:|---|
| Installation and deployment | 20% | 25 | 5.00 | Real bootstrap/profile code and installer CI; no production-supported Panel/Node split, no clean-VM acceptance, default main is not canonical. |
| Core functionality | 20% | 55 | 11.00 | Real routing, whitelist, guard, API, WARP and migration paths; live integrations/traffic not verified. |
| Configuration and CLI UX | 10% | 60 | 6.00 | Interactive menus and read-only CLI; no mutating CLI, two config contracts, overview remains partial. |
| Integrations | 15% | 40 | 6.00 | Real Docker/API/systemd/nft/HAProxy adapters; substantial use of fixture collaborators and manual topology hand-offs. |
| Security | 15% | 65 | 9.75 | Least privilege, typed confirmations, fail-closed boundaries and CAS/journals; runtime firewall/Panel/proxy acceptance absent and dependency lock incomplete. |
| Reliability and recovery | 10% | 45 | 4.50 | Local transaction recovery and journals; cross-component Extended+ partial apply, Restore disabled and limited backup scope. |
| Documentation and operability | 10% | 55 | 5.50 | Rich README/component docs, but no single verified release guide and stale historical branch instructions. |
| **Total** | **100%** | | **47.75%** | **Product readiness ≈ 48%.** |

### 14.2 Separate evidence metrics

| Metric | Estimate/status | Basis |
|---|---:|---|
| Code completeness | ~65% | Many major component paths exist; Panel/Node topology, full cascade, dependency closure and end-to-end automation remain partial. |
| Automated test evidence maturity | ~60% | Manifest contains 100 tests (61 fast, 39 integration) and 20 required coverage items; numerous cases are fixtures/mocks. This is not line/branch coverage. |
| Runtime verification | 15% | Exact canonical CI passes, but no fresh VM, real Panel/Node, full public ingress or firewall acceptance. |
| Operational readiness | ~30% | Read-only CLI, TUI and multiple component runbooks exist; no release channel, full recovery or end-to-end production topology. |
| MUP-Production readiness | ~25% | Some single-host paths are implemented, but product topology and first-install live acceptance are unresolved. |
| Full product readiness | ~20% | Cascade, ingress, security, migration, dependency and Restore work remain. |

### 14.3 Historical architecture readiness

The previous 12-direction weighted Integrated readiness remains 53.88% (uncertainty 51–57%) as the latest recorded score. No PR #70/#71 work is credited because neither is merged into canonical. This audit does not raise integrated readiness on code/CI evidence alone.

## 15. What is required before a new VPS deployment

A new production VPS deployment is supportable only after all of the following are true:

- A release tag/ref and exact tested SHA are selected and bootstrap defaults to that release.
- The intended Remnawave Panel/Node topology is production-supported and documented.
- A fresh disposable Ubuntu 24.04 VM has completed the exact release install.
- Expected Docker containers/images and health, Panel API, Node Online status, systemd services and listeners are verified.
- Any selected Client Whitelist/Server Guard/nftables/HAProxy feature has passed its own live acceptance on that topology.
- Independent provider snapshot plus database/volume backup exists. Do not rely on project Restore.
- Runtime rollback path for the particular proposed mutation is proven.
- The operator has read the exact release Operational Guide and understands disabled/manual features.

**Current conclusion:** the project is ready for controlled development and disposable-host evaluation, not for an unqualified production rollout to a new VPS. The first operational milestone should be one complete fresh-install MUP on Ubuntu Server 24.04 with the topology decision settled, not another broad refactor.
