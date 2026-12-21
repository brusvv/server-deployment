# Installer and integration acceptance backlog

> **Active target:** `feature/mtproxyl-haproxy-nginx-inspector` (PR #18, draft)  
> **Documentation/CI baseline:** `b9d5e6ed4aff952daff0269bddbc821400c04f78` (2026-12-06)
> **Latest source-code CI baseline:** `bf40557e25afa85ede4451a65eea77ebfa052cb8` (2026-12-06)  
> **Purpose:** consolidate the integration/acceptance gaps identified during the installer audit. This document supplements, and does not replace, the [installer validation plan](INSTALLER_VALIDATION_PLAN.md), [test catalog](TEST_CATALOG.md), [defect backlog](DEFECT_BACKLOG.md) and [HAProxy/MTProxyL acceptance plan](HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md). The detailed Routing Protection test matrix is maintained in [Routing Protection acceptance plan](ROUTING_PROTECTION_ACCEPTANCE_PLAN.md).

## Evidence policy

A result belongs to an exact source SHA, environment, command and evidence artifact. Keep these levels separate:

1. Static source/syntax checks.
2. Local regression tests with temporary files and fixtures.
3. Mocked integration tests (Docker, API, external commands).
4. Pseudo-terminal installer/menu tests.
5. Disposable-VM installation and recovery.
6. Two-node transport/routing acceptance.
7. Live public endpoint, Panel and client acceptance.

Passing a lower level does not prove a higher one. Do not mark a feature PASS because its source code or a mock test exists.

Do not use production VPSs for fault injection. Do not modify `main`, existing live Panel profiles, firewall rules or active routing as part of this backlog.

## Current implementation boundary at the reviewed SHA

The active branch is substantially newer than the earlier fingerprint-hardening audit baseline. The older audit backlog must not be used as a statement of current source state.

### Installer profiles

The profile definitions currently declare:

| Profile | Required stage order | Optional stages | Actual boundary |
|---|---|---|---|
| Standard | `preflight → backup → system → remnawave → api → validate` | `api` | eGamesAPI combined Panel + local Node; shared API token is provisioned in the install hand-off or configured later |
| Extended | `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque` | `api`, `proxy-stack`, `warp-masque` | One optional MTProxyL + HAProxy ingress stage; requires Xray loopback inbound |
| Extended+ | `preflight → backup → system → remnawave → api → proxy-stack → validate → routing-protection → warp-masque` | `proxy-stack`, `warp-masque` | API and Routing Protection mandatory; proxy stack and WARP remain optional |
| Cascade A / Entry | `preflight → backup → system → validate` | — | Host preparation only; no Node registration, VLESS inbound or A→B routing |
| Cascade B / Panel + Exit | `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque` | `api`, `proxy-stack`, `warp-masque` | Panel + local Exit; live bridge is not automatically provisioned |

The eGamesAPI combined Panel + Node path remains explicitly documented as not recommended by upstream for production. A production-safe Panel-only / Node-only flow still requires a separately demonstrated implementation or a clearly documented operator-managed alternative.

### Remnawave API authentication and Routing Protection

The active branch contains shared Remnawave API code and Routing Protection components: Client Whitelist (five subscription-template formats), Server RU Guard for Xray Config Profiles, and nftables RU Guard. Their detailed test matrix, expected behavior, fault injection, rollback, runtime checks and acceptance gates are specified in [Routing Protection acceptance plan](ROUTING_PROTECTION_ACCEPTANCE_PLAN.md).

**Shared API token contract (current implementation):** one credential named `server-deployment` is reused by five API consumer categories and carries exactly ten endpoint scopes:
- `config-profiles:list`
- `config-profiles:get`
- `config-profiles:update`
- `subscription-template:list`
- `subscription-template:get`
- `subscription-template:update`
- `hosts:list`
- `subscription-settings:get`
- `subscription-settings:update`
- `nodes:list`

The three write-capable endpoint families are Config Profiles, Subscription Templates and Subscription Settings. Hosts and Nodes are read-only. The token excludes wildcard/resource-wide grants, user administration, Host/Node mutation and Squad changes. Important limitation: endpoint-level `config-profiles:update` and `subscription-template:update` are not scoped to one specific profile/template; token permissions are limited by endpoint, not by individual object UUID.

Source presence and local tests do not establish:
- that the deployed Panel advertises and enforces the exact ten endpoint scopes for all five API consumer categories;
- that the created token contains only the minimum endpoint scopes required by enabled consumers, with a 365-day lifetime and no wildcard/resource-wide grants;
- that token creation, persistence, revocation and failure recovery work against the exact supported live Panel version;
- that API-token management calls use the required browser client-type header for admin JWT requests, including remote HTTPS Panel URLs;
- that whitelist provenance, five-format rendering, Panel apply/read-back and compensation rollback work against real templates and clients;
- that Xray RU Guard policy, DNS preflight, apply/reload and rollback behave correctly against a real Panel and Xray runtime;
- that nftables RU Guard applies safely in the kernel, coexists with existing firewall managers, preserves SSH/control-plane access and survives reboot;
- that all three components are wired into the intended installer/menu workflow with independent opt-in, preview, confirmation, status and safe disable.

These points need explicit acceptance evidence before being described as production-ready.

### CI and PTY test harness

The current workflow is split into two jobs:
- `fast-static` runs `tests/ci-fast.sh`;
- `integration-regression` runs `tests/ci-integration.sh`.

The orchestration suite is modular under `tests/orchestration/`. At the reviewed SHA, its four PTY loops use `select.select()` before `os.read()`, so the test deadlines can interrupt waiting for terminal input. This addresses the blocking-read defect found in the older test harness. It does **not** by itself prove the scenarios pass.

GitHub Actions run [#997](https://github.com/brusvv/server-deployment/actions/runs/47615421206) completed successfully for exact SHA `329c418569d4d5115234e5181b0d7b1bf4b278e8`: both `Fast and static regressions` and `Integration and filesystem regressions` passed. This is CI-only evidence; it does not establish disposable-VM, live Panel, firewall-runtime or two-node acceptance.

## Remaining acceptance work

### P0 — Disposable-VM installation matrix

Run clean supported Debian/Ubuntu VMs for:
- Standard fresh install, including accept/refuse paths for the optional API-auth stage;
- Extended with each optional integration declined;
- Extended with MTProxyL and HAProxy prerequisites present;
- Cascade A preparation-only;
- Cascade B Panel + local Exit;
- required-stage failure and optional-stage failure/skip injection;
- rerun on an already provisioned disposable VM;
- reboot persistence and clean uninstall/reinstall where supported.

Record the OS image, VM snapshot ID, exact repository SHA, commands, stage logs, container image IDs/digests, active listeners, firewall state and final service health. Never substitute a production VPS for this matrix.

### P0 — Production Panel-only / Node-only path

The current Standard and Cascade B profiles use eGamesAPI combined Panel + local Node mode. Upstream does not recommend this combined mode for production.

Before production use:
- implement explicit Panel-only and Node-only workflows with tested prerequisites and ownership boundaries; or
- document a deliberate operator-managed production path, including exact steps and checks.
- prove that attaching/reusing the local Exit does not create duplicate Node containers, replace a Config Profile or lose existing inbounds.
- retain the combined path only as a clearly labelled development/test option unless its production suitability is independently demonstrated.

### P0 — Complete Cascade A Entry Node lifecycle

The A profile is host preparation only. A separate Entry Node capability must be designed and gated behind explicit confirmation.

Acceptance must prove:
- registration against the intended B Panel and a healthy Node heartbeat;
- VLESS + XHTTP inbound creation and read-back;
- reviewed port and control-plane access restrictions;
- no accidental replacement of existing Config Profiles or inbounds;
- Xray config validation, service health and reboot persistence;
- idempotent rerun, failure injection and rollback.

Do not enable user traffic until B, the bridge and routing have independently passed acceptance.

### P0 — API authentication against a disposable Panel

The local API tests do not replace a live compatibility check. Against a disposable supported Remnawave Panel, verify:
- administrator login and API token issuance;
- retrieve the administrator-only `GET /api/tokens/scopes` catalog and verify the actual `wildcard` / `resources[]` / `endpoints[]` response contract;
- confirm the created token contains exactly the ten scopes listed in the shared-token contract above and expires after 365 days;
- verify that missing/ambiguous catalog data or unavailable fine-grained scopes causes setup to fail closed before token creation (no wildcard or resource-wide fallback);
- secure on-disk permissions and ownership;
- API request authentication and response parsing;
- reconnect/replacement behavior and explicit revocation/rotation procedure;
- interruption after remote token creation but before local persistence;
- automated DELETE rollback after Config Profile validation or local persistence failure, using the short-lived admin JWT; verify the token UUID returned by POST /api/tokens and confirm the DELETE request is accepted;
- remote HTTPS token-management requests include X-Remnawave-Client-Type: browser without spoofing forwarded-IP/proto headers;
- malformed responses, expired credentials, TLS failures and Panel version incompatibility;
- no token or login credential in terminal logs, CI logs, backups or error messages.

Record Panel version, exact source SHA and sanitized evidence. Never use a production API token in tests.

### P0 — Routing Protection runtime and rollback acceptance

The branch contains local test coverage for routing primitives and guards. Add disposable-host acceptance for:
- whitelist import, normalization, provenance and deterministic rendering;
- malformed, empty, stale and partially unavailable source data;
- fail-closed behavior for RU CIDR data and explicit operator override rules;
- Xray RU Guard generation, syntax validation, apply and read-back;
- nftables RU Guard apply, persistence and coexistence with pre-existing rules;
- SSH/control-plane preservation and prevention of accidental lockout;
- failure after each mutation boundary and complete rollback;
- disable/uninstall behavior that removes only project-owned rules;
- reboot persistence and idempotent re-application.

Run with a console/snapshot recovery path available. Do not test firewall lockout behavior on a remotely managed production VPS.

### P1 — eGamesAPI upstream compatibility and rollback

Existing synthetic fixtures are useful for deterministic patch tests but do not alone prove compatibility with the pinned upstream module.

Use a license-compatible fixture derived from the exact pinned upstream commit, or fetch that exact commit in CI and extract the required source into a temporary fixture. Record provenance and SHA-256.

Test exact-source check/apply, repeated apply, source drift refusal, missing/disconnected Node refusal, enable/disable, direct Geo Bridge policy, port mismatch, teardown while disabled, preservation of unrelated upstream code and rollback when the second patch fails.

### P1 — HAProxy ownership, rollback and HTTP-01

Use the dedicated [HAProxy/MTProxyL acceptance plan](HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md) as the detailed test specification. At minimum, disposable-host acceptance must verify:
- systemd unit, binary and config ownership match;
- no public 80/443 listener is stolen from an existing frontend;
- candidate config failure leaves active config byte-for-byte unchanged;
- reload failure restores and re-applies the original config;
- backend readiness is checked for each required service;
- HTTP redirect and ACME HTTP-01 challenge behavior work against a local HTTP fixture;
- pending plans are not reported as completed installation.

A successful `haproxy -c` alone is not integration PASS.

### P1 — Public Nginx and Remnawave fingerprint acceptance

The Nginx helper and mocked tests do not establish public response behavior. On a disposable public test deployment, verify:
- Panel and subscription endpoint response headers;
- `server_tokens off` on the effective active Nginx configuration;
- dummy `support-url` removal and expected `profile-title` value where configured;
- error responses, alternate vhosts and redirect behavior;
- persistence after upstream update and container recreation.

Use disposable accounts and redact UUIDs/tokens from evidence.

### P1 — Backup/Restore as application recovery

Archive safety and filesystem restore tests are not PostgreSQL/Valkey or full Remnawave recovery. On a disposable environment:
- create a project archive;
- corrupt/remove selected fixture files;
- restore and verify hashes, ownership and modes;
- inject extraction/rename failures and document partial-restore behavior;
- separately back up and restore database/volume state if application recovery is claimed;
- document exclusions and verify service health after recovery.

Do not describe the project tar archive as a database-consistent backup or provider-level VPS snapshot.

### P1 — Full two-VM A → B bridge acceptance

Only after A and B independently pass:
- create B's dedicated Shadowsocks inbound and A's outbound through the documented eGamesAPI workflow;
- restrict B TCP and UDP access to A's observed source address;
- test TCP and UDP independently;
- verify RU destinations exit A and non-RU destinations exit B;
- verify DNS, IPv4/IPv6, MTU and long-lived flows;
- stop B/bridge and prove traffic does not silently leak directly from A;
- reboot both VMs and verify persistence;
- teardown in documented order and prove unrelated B inbounds survive.

A single-host loopback simulation is not evidence for this test.


### P1 — Remnawave API token least-privilege acceptance

On a disposable **Remnawave Panel 3.0.0+** matching the version selected by the supported eGamesAPI installation path:
- authenticate as administrator and read `GET /api/tokens/scopes`;
- verify the installer resolves the exact ten-scope union from the live catalog: Config Profiles list/get/update; Subscription Templates list/get/update; Hosts list; Subscription Settings get/update; Nodes list;
- create the token and confirm the returned `scopes` contain only those required permissions and the expiry is 365 days;
- verify Config Profile list/get/update, Subscription Template list/get/update, Hosts list, Subscription Settings get/update and Nodes list work with the shared token;
- verify unrelated resources, User administration, Host/Node/Squad mutations and other unlisted endpoints are denied;
- verify token reuse, expiry handling, revocation rollback and secret-safe logs;
- confirm the eGamesAPI Subscription Page token remains unchanged.

Panel 2.x is explicitly out of scope and does not need to be tested. For the supported 3.0.0+ target, if the Panel does not expose the documented scope catalog (`wildcard` plus grouped `resources`/`endpoints`) or does not advertise the exact fine-grained permissions, setup must stop before minting a token; do not restore wildcard permissions as a compatibility workaround.

## Acceptance record

Use [ACCEPTANCE_EVIDENCE_TEMPLATE.md](ACCEPTANCE_EVIDENCE_TEMPLATE.md) for each run. Record at least:
- branch and exact commit SHA;
- workflow URL or VM snapshot identifier;
- command and test scope;
- OS/runtime versions;
- PASS/FAIL/BLOCKED/SKIPPED/NOT_RUN;
- sanitized logs and observed state;
- limitations and follow-up defects.

## Execution order

1. Obtain completed fast/static and integration CI for the exact current SHA.
2. Complete disposable-VM Standard, Extended, Cascade B and fresh-install tests.
3. Validate API authentication against a disposable Panel.
4. Run Routing Protection apply/rollback/reboot acceptance on disposable hosts.
5. Close eGamesAPI upstream fixture and HAProxy rollback/ownership gaps.
6. Implement and accept the Entry Node lifecycle.
7. Complete the two-VM bridge acceptance.
8. Complete public fingerprint and application recovery acceptance.
9. Reassess production readiness only after the relevant evidence is attached to the exact release SHA.


## CI evidence — 06.12.2026

GitHub Actions run [#1009](https://github.com/brusvv/server-deployment/actions/runs/47619116942) completed with conclusion `success` on exact SHA `d6398e7d90c44aadc89d026739ed01fb0fb48864`.

- `Fast and static regressions`: success — ShellCheck, Bash syntax, Python compilation, manifest validation (37 tests / 18 required coverage items), and fast regression suite including Cascade Entry's no-domain preflight fixture.
- `Integration and filesystem regressions`: success — PTY orchestration, system-stage consent guard, HAProxy readiness, eGamesAPI adapters, Nginx/container checks, logging and TTY hand-off, Backup/Restore safety, and bootstrap refresh.
- Run #1008 on the preceding SHA failed because the new Entry preflight test fixture omitted exported port variables; #1009 passes after the fixture was corrected. Port validation itself was not relaxed.
- The run verifies CI only. No disposable VM, real Remnawave Panel, live nftables apply, public endpoint, or two-VM bridge was exercised.
- CI output warns that `actions/checkout@v4` and `actions/setup-python@v5` target Node.js 20, which GitHub is forcing onto Node.js 24. This is a maintenance warning, not a failed check.


## CI evidence — 06.12.2026 (API token lifecycle hardening)

GitHub Actions run [#1024](https://github.com/brusvv/server-deployment/actions/runs/47626396988) completed successfully on exact SHA `1b40a02c8c56e521260bbe0a9253c1e1811e84a0`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Local tests cover token UUID parsing, admin-JWT DELETE rollback after Config Profile validation failure, rollback after local persistence failure, cleanup-failure warning without leaking the token secret, and the required browser client-type header on remote HTTPS admin token calls.
- This remains automated/mock evidence. The helper now queries the Panel's administrator-only `GET /api/tokens/scopes` catalog and requests only the advertised fine-grained Config Profile list/get/update permissions; it refuses wildcard fallback and sets a 365-day lifetime. Unit fixtures cover scope extraction and fail-closed behavior.
- Disposable Panel acceptance for the real scope catalog, successful list/get/PATCH with the issued token, denial of unrelated API operations, actual expiry value, POST/GET/DELETE token management, interrupted-process recovery, and supported Panel-version compatibility remains NOT_RUN.


## CI evidence — 06.12.2026 (least-privilege API token)

GitHub Actions run [#1037](https://github.com/brusvv/server-deployment/actions/runs/47627296125) completed successfully on exact SHA `4ffa60c43282553cfda06d1e61a341137d454ec6`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Tests cover administrator-JWT retrieval of the scope catalog, exact Config Profile list/get/update scope selection, rejection of resource-wide read/write scopes in place of fine-grained endpoint scopes, fail-closed behavior when required permissions are missing, 365-day expiry, WARP integration fixtures and the existing token rollback contract.
- This is mock/CI evidence. Live Panel scope-catalog compatibility and permission-denial checks remain NOT_RUN.


## Supported Remnawave Panel baseline

- Minimum supported version: **3.0.0**.
- Panel 2.x compatibility is not a project goal; no 2.x test matrix is required.
- API token scope catalog contract: administrator-only `GET /api/tokens/scopes`, response envelope `response`, `wildcard`, grouped `resources`, and per-resource `endpoints` entries containing `key`, `method`, and `path`.
- Automated tests reject missing catalog fields, duplicate Config Profiles resource groups, missing/ambiguous endpoint mappings, resource-wide scope substitutions and wildcard fallback.
- Live acceptance should target the Panel 3.x version actually selected by the pinned eGamesAPI install path. Do not claim compatibility with every historical 3.x release unless each is tested.


## CI evidence — Panel 3.0+ scope-catalog contract — 06.12.2026

GitHub Actions run [#1047](https://github.com/brusvv/server-deployment/actions/runs/47627742454) passed both jobs on exact SHA `bf40557e25afa85ede4451a65eea77ebfa052cb8`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Tests validate the real catalog envelope (`wildcard`, grouped `resources`, endpoint `key/method/path`), reject a missing wildcard field and duplicate Config Profiles resource groups, and reject broad resource scopes in place of exact endpoint scopes.
- Documentation now sets Remnawave Panel 3.0.0+ as the minimum supported baseline. Panel 2.x is out of scope.
- Live disposable Panel acceptance remains NOT_RUN; the CI suite uses fixtures and does not prove live Panel behavior.


## API token least-privilege implementation record — 06.12.2026

The current branch implementation in `lib/remnawave_api.py`:
- obtains the Panel's administrator-only `GET /api/tokens/scopes` catalog before minting;
- validates the catalog envelope and requires one unambiguous Config Profiles resource group;
- maps the exact operations `GET /config-profiles`, `GET /config-profiles/{uuid}` and `PATCH /config-profiles` to the fine-grained keys `config-profiles:list`, `config-profiles:get` and `config-profiles:update`;
- rejects missing/duplicate endpoint mappings, missing catalog fields, broad resource-level scopes and wildcard fallback;
- requests a 365-day token lifetime (reduced from 3650 days);
- uses the short-lived administrator JWT for token management and rollback, with `X-Remnawave-Client-Type: browser`; forwarded headers remain loopback-only;
- attempts token deletion if post-mint validation or local persistence fails, without logging the one-time secret;
- keeps the eGamesAPI Subscription Page credential separate.

The current shared-token consumer audit identifies WARP/MASQUE as the active Config Profile consumer. Routing Protection and other possible integrations are not to be treated as current consumers until implemented and explicitly added to the scope contract.

### Automated evidence

GitHub Actions run [#1047](https://github.com/brusvv/server-deployment/actions/runs/47627742454) passed both jobs on source SHA `bf40557e25afa85ede4451a65eea77ebfa052cb8`. The tests cover the actual catalog fixture shape, exact endpoint scopes, missing/duplicate catalog data, rejection of broad scopes and wildcard fallback, expiry and WARP integration fixtures.

The documentation-only follow-up run [#1049](https://github.com/brusvv/server-deployment/actions/runs/47627806883) passed both jobs on SHA `b9d5e6ed4aff952daff0269bddbc821400c04f78`.

### Still NOT_RUN

- disposable Panel 3.x compatibility against the exact release selected by the pinned eGamesAPI path;
- live token creation and read-back of actual scopes/expiry;
- successful list/get/PATCH using the least-privilege token;
- denial of unrelated and destructive API operations;
- live DELETE rollback and orphan-token behavior after injected failure;
- process interruption/crash recovery between remote token creation and local persistence.

Panel 2.x is out of scope. Do not mark the API integration fully accepted until the disposable Panel checks above are recorded against an exact source SHA.

## Current branch work — localization and SNI ingress (2026-12-11)

### Localization and terminal UX
- [x] Correct stale CI assumptions for profile names, current Extended+ confirmation and current cascade menu wording.
- [x] Translate the domain wizard, Xray loopback/PROXY Protocol operator runbook, MTProxyL hand-off, HAProxy setup/rollback, SNI bootstrap enable/disable, backup/restore, and selected preflight/API messages.
- [x] Use the same ASCII `y/n` confirmation contract in every language: `[y/N]` (default No); Russian prompt text stays localized; empty input remains a safe decline. Cyrillic `д/н/да/нет` are not accepted as confirmation input.
- [x] Show localized stage names in profile summary rather than internal stage IDs.
- [x] Add ANSI highlighting for menu headings, progress, prompts and status messages; respect `NO_COLOR` and `TERM=dumb`.
- [ ] Complete the full user-visible string audit across every module and management helper; retain protocol names, CLI options, API paths and config keys verbatim with Russian explanations.
- [x] Localize remaining raw operator-facing output found in the Xray network-adapter and HAProxy stages; preserve literal environment keys and protocol fields.
- [x] Highlight shared confirmation prompts in cyan using Readline non-printing markers; keep prompt width/cursor calculation correct.
- [x] Extend PTY confirmation coverage for Russian/English affirmative and negative answers, input editing, ANSI color, NO_COLOR=1 and TERM=dumb.
- [x] Localize the Remnawave user-migration menu and MTProxyL installer-path validation errors.
- [x] Add Readline-safe cyan highlighting to Routing Protection profile/schedule prompts and destructive component/self-removal phrase prompts; preserve exact confirmation words YES, REMOVE and DELETE.
- [x] Remove a redundant second component-removal confirmation check discovered during the localization review.
- [ ] Add isolated PTY tests for destructive component removal and self-removal confirmation/refusal paths.
- [x] Run and pass the full fast/static and integration CI jobs on exact code head `c3c568eddf56ffb8948e7e322a06d9a87d08144c` ([push CI run](https://github.com/brusvv/server-deployment/actions/runs/48781923755)); both jobs succeeded. PR workflow [#48781928428](https://github.com/brusvv/server-deployment/actions/runs/48781928428) was still in progress at the last status check.
- [ ] Complete clean disposable-VM install tests in Russian and English.

### CI evidence after unified y/n and Node activation hand-off — 2026-12-11

The exact code HEAD `e9e33f0ec936749c547c744cada94265ee61d927` passed:
- Push run [#48782527581](https://github.com/brusvv/server-deployment/actions/runs/48782527581): Fast/static and Integration/filesystem — PASS.
- PR run [#48782533907](https://github.com/brusvv/server-deployment/actions/runs/48782533907): Fast/static and Integration/filesystem — PASS.
- PR run [#48782533953](https://github.com/brusvv/server-deployment/actions/runs/48782533953): migration API fixtures — PASS.

These are automated repository checks, not live VPS acceptance. Operator-provided listener evidence is recorded separately in the SNI test profile section.

### SNI loopback inbound test profile
- [x] Operator selected dedicated test Config Profile `StealConfig`.
- [x] Operator ran managed `apply`; command returned `Applied: ACTIVE` and recorded protected backup `/var/lib/server-deployment/remnawave/config-profile-backups/haproxy-xray-inbound-add-20261210T234922Z.json`.
- [x] Operator confirms `Steal-Haproxy` is now present/enabled on the intended test Node in Core Configuration; runtime listener read-back is still pending.
- [x] Operator confirms `Steal-Haproxy` is enabled in the same Internal Squad(s) as `Steal` (operator-confirmed; not independently read back through the Panel API).
- [x] Operator verified with `sudo ss -lntp 'sport = :1443'` and `sudo ss -lntp 'sport = :443'`: `127.0.0.1:1443` and `*:443` both report LISTEN and are owned by the same `rw-core` process (PID 104279 in the supplied snapshot).
- [ ] Confirm 1443 is not public and is not exposed by a Host/subscription.
- [ ] Test client traffic through temporary HAProxy/MTProxyL bootstrap with PROXY protocol.
- [ ] Only after separate acceptance, plan final public TCP/443 cutover. No public Host reassignment or cutover has been performed or approved here.

Operator update — 2026-12-11: `Steal-Haproxy` is enabled on the intended Node and in the same Internal Squad(s) as `Steal` (operator-confirmed). The supplied `ss` output independently confirms both Xray listeners: `127.0.0.1:1443` and public `*:443` are LISTEN under the same `rw-core` PID. The Squad membership itself has not been independently queried through the Panel API. This does not prove Panel Node heartbeat, public unreachability of 1443 or end-to-end PROXY/client traffic.
- [ ] Verify Node Online independently in Remnawave Node status/heartbeat; socket ownership alone does not establish Panel heartbeat health.

The operator-applied Config Profile change is not a Node-runtime or traffic PASS. Keep the existing public Host and `Steal :443` in place until the manual Node/Squad and traffic checks are complete.

#### Full user-visible string audit — first repository pass (2026-12-11)
#### Follow-up audit pass — Python CLI helpers and Remnawave migration (2026-12-11)

Additional user-facing CLI work completed:
- `lib/domain_route_inspector.py`: localized Node/active Config Profile and Inbound/User selection, target/IP/protocol/port prompts, quick result and detailed report labels, read-only/coverage explanations, and direct domain/IP/config-validation errors. Ordinary detail-report confirmation uses `[y/N]` and accepts only `y`/`yes`; Enter and Cyrillic `д/да` decline.
- `lib/haproxy_bootstrap_manager.py`: localized status output, key enable/disable confirmation explanations, failure/rollback/success messages and argparse help; technical flags and typed `READY` confirmation remain literal.
- `lib/routing/haproxy_xray_inbound.py`: localized status, profile picker, menu, candidate/preview summary and action explanations; exact typed safety phrases `SINGLE-NODE`, `PATCH` and `REMOVE` remain unchanged. Fixed ANSI formatting to emit actual escape sequences.
- `lib/routing/protection_manager.py`: localized domain provider and RoscomVPN category selection prompts; provider names, paths, tags and API identifiers remain unchanged.
- `lib/warp_masque.py`: unified optional WARP setup confirmation to ASCII `y/n` and added rejection of Cyrillic keyboard-layout aliases.
- `lib/remnawave-users.sh`: added RU/EN message selection across migration preflight, apply results and read-only related-data audit; the typed `yes` safety phrase remains exact.
- `installer/manage.sh`: translated the backup path/name prompts through both language dictionaries.

Regression coverage added/extended:
- `tests/uninstall-pty.py` is registered in `tests/ci-integration.sh` and `tests/test-manifest.json`; it drives component removal and self-removal through PTYs, covering `y/N` decline, Enter, malformed/wrong safety phrases and successful typed confirmation in isolated temporary fixtures.
- `tests/haproxy-bootstrap-manager-ux.py` checks RU/EN manager status and `--help` output in fast CI.
- `tests/remnawave-users-i18n.sh` checks RU/EN message selection and bilingual migration prompts in fast CI.
- Extended `tests/domain-route-inspector.py`, `tests/haproxy-xray-inbound.py`, `tests/routing-protection-manager.py` and `tests/orchestration/management_menu.py` with language/ANSI/prompt regressions.

Audit boundary still open:
- This is a staged source audit, not a proof that every user-visible string in every helper is translated. Continue the line-by-line pass over less frequently used `lib/routing` commands, rollback-only branches, API failure paths, and helper scripts under `checks/`/`scripts/`.
- Raw exceptions from system libraries, Docker, Git, filesystem and third-party APIs can still surface in English after a localized prefix. Review each direct CLI call site and wrap the message where it is actionable; do not translate identifiers, command output, config keys, API scopes or protocol tokens.
- Clean disposable-VM install and full management tests in both RU and EN remain a separate acceptance gate.

Reviewed the current branch's installer entrypoints, localized language dictionaries, management renderer, modules/00–15, core shell/Python helpers, routing CLI helpers, check scripts and profile entrypoints. This is a source review, not a claim that every exposed helper string is now translated.

Findings fixed in this pass:
- `installer/main.sh`: corrected reversed Russian/English translations for MTProxyL and HAProxy manual-stage labels.
- `modules/10-uninstall-self.sh`: now sources `lib/common.sh`, so its Readline-safe highlighted confirmation prompt is defined and available when the module is invoked as a separate process.
- `modules/09-uninstall-components.sh`: made the HAProxy binary directory and WARP state path resolve from explicit configured/default values so destructive PTY fixtures can use isolated temporary roots without touching host paths.
- `lib/warp_masque.py`: removed Cyrillic-layout yes/no aliases; WARP's optional setup now uses the shared ASCII `y/n` answer contract, with unit coverage for y/yes, n/no, Enter, and rejection of д/да/т/нет.

Still open from this audit:
- The interactive Domain Route Inspector, HAProxy bootstrap manager, loopback-inbound helper and parts of Routing & Protection Python CLIs still have English operator-facing menus/status/error output. Keep technical keys, API routes, protocol names and CLI flags literal; localize the surrounding labels and explanations.
- Low-level validation exceptions in library modules are generally English; decide per call site whether they reach operators directly or are wrapped by a localized stage/CLI error before translating them.
- Continue reviewing all supporting scripts and rare rollback/error paths, and add bilingual PTY/contract coverage for every interactive helper.

Destructive-flow PTY acceptance:
- Added `tests/uninstall-pty.py`; it drives both removal scripts in PTYs, uses fake Docker/systemctl commands and a recording `rm` shim, and keeps component targets in temporary directories.
- Registered the new suite in `tests/ci-integration.sh` and `tests/test-manifest.json`. CI execution for the current HEAD is pending; source registration is not yet a test PASS.

### Localization source review — additional findings and boundaries

#### Standalone routing/protection CLI localization — 2026-12-11

Additional direct CLI surfaces reviewed and localized:
- `lib/routing/client_protection.py`: Client Whitelist format coverage, reversible-template explanation, APPLY/DISABLE prompts, cancellation and status output. Typed `APPLY` and `DISABLE` remain exact.
- `lib/routing/nft_guard.py`: nftables Guard apply prerequisites, scope explanation, APPLY prompt, cancel and error prefix. Typed `APPLY` remains exact; JSON status/result payloads are unchanged.
- `lib/routing/server_guard.py`: VPS-A outbound selection, operator explanation of Cascade/Single-server modes, DNS preflight notes and Apply/Rollback prompts and outcomes. Typed `YES`, `APPLY` and `ROLLBACK` remain exact.
- `lib/routing/protection_manager.py`: provider selection, RoscomVPN category prompts, editor failures, DLC checkout failures, source override validation/save and confirmation errors.
- Added RU/EN helper assertions to `tests/client-protection.py`, `tests/nft-guard.py` and `tests/server-guard.py`; all three are in `tests/ci-fast.sh`.

Remaining audit boundary:
- Direct user-facing helper output under `checks/`, other less-frequently invoked `lib/routing` flows, and rollback/error branches still need a separate exhaustive scan. Do not mark the entire repository string audit complete yet.
- Raw OS/Docker/Git/HTTP library exceptions may include English vendor text. Keep a localized operator explanation around the original cause where the exact upstream detail is useful.
- The destructive removal PTY integration suite is registered and its current Integration/filesystem job has passed; Fast/static verification is still running for the latest source batch.
#### Confirmation input contract — 2026-12-11

All ordinary yes/no prompts use the ASCII input contract in both languages: `[y/N]`. `y`/`yes` accepts; `n`/`no` declines; Enter declines. The surrounding question and explanatory text are localized, but Cyrillic `д`, `н`, `да`, and `нет` are not accepted as confirmation tokens. The domain wizard follows the same contract for both the HTTP → HTTPS question and the final save confirmation. This rule does not replace typed safety phrases (`YES`, `REMOVE`, `DELETE`, `PATCH`, `SINGLE-NODE`), which remain exact and unchanged.

The shared menu renderer already provides cyan section headings and option numbers, white primary titles, muted subtitles, green/warning/bad status values, and yellow warning labels. Stage logs color only the timestamp/level prefix; persisted log lines remain plain text. The common confirmation prompt and HAProxy stage confirmation now use the same cyan prompt treatment with Readline markers. The domain wizard keeps its own TTY-aware prompt handling.

The 2026-12-11 pass additionally localized operator-facing output in `modules/03-network-adapter.sh`, `modules/04-mtproxyl.sh`, `modules/05-haproxy.sh`, the Remnawave user-migration menu, uninstall flows and Routing Protection prompts. Russian menu copy was also polished to translate incidental English phrases such as read-only, host-wide, and production while retaining exact product, protocol and API identifiers. Technical identifiers such as `XRAY_SEND_PROXY`, `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED`, `HAPROXY_CONFIG`, `acceptProxyProtocol`, `PROXY protocol`, `systemd`, `HAProxy` and `Xray` remain literal where they identify actual settings or components.

Automated PTY coverage now asserts localized prompt suffixes and the presence/absence of ANSI escapes for color-capable, `NO_COLOR=1` and `TERM=dumb` terminals. The domain-wizard PTY test also checks its cyan prompt/header output. These tests are in the existing fast/static and integration workflows; this does not replace a full source-string audit.

### CI evidence status
The exact code head `dc0ca6050c5baaab7760cda918743ef4e5ea6523` passed both GitHub Actions jobs:
- Fast and static regressions — PASS.
- Integration and filesystem regressions — PASS.
Evidence: [workflow run 48781068668](https://github.com/brusvv/server-deployment/actions/runs/48781068668).

This verifies automated repository checks only. The full string audit, isolated destructive-flow PTY coverage, and clean disposable-VM install tests in Russian and English remain open.


### Unified y/n change and CI — 2026-12-11

- All ordinary yes/no prompts now show `[y/N]` in both locales. Russian question text remains Russian; accepted answers are ASCII `y`/`yes` and `n`/`no`; Enter declines. Cyrillic `д`, `н`, `да`, `нет` are not accepted as yes/no answers.
- Applied to shared `confirm()` and both confirmation points in `installer/domain-wizard.sh`.
- Updated `tests/installer-confirmation-ux.py` and `tests/installer-domain-wizard.py`. PTY coverage asserts the new suffix and the absence of the old Cyrillic suffixes; affirmative and negative Russian-mode input uses ASCII `y` and `n`.
- Exact code HEAD: `c3c568eddf56ffb8948e7e322a06d9a87d08144c`.
- Push run [#48781923755](https://github.com/brusvv/server-deployment/actions/runs/48781923755): Fast/static — PASS; Integration/filesystem — PASS.
- PR run [#48781928428](https://github.com/brusvv/server-deployment/actions/runs/48781928428) was running at the last status check; no PR-run PASS is claimed until it finishes.
- This confirms CI test results only. Full string audit, isolated destructive-action PTY acceptance and clean disposable-VM installation in both languages remain open.


### Work and verification plan update — 2026-12-11 19:52 MSK

#### Completed in source / registered tests
- [x] Ordinary yes/no prompts standardized to `[y/N]` in RU and EN. Accepted answers are ASCII `y/yes` and `n/no`; Enter declines; Cyrillic aliases are intentionally rejected.
- [x] Added RU/EN operator messages for the shared Remnawave API token setup/status path in `lib/remnawave_api.py`, including administrator authorization, API URL, requested scopes, token validation/storage and cleanup warnings.
- [x] Added bilingual Markdown report rendering for routing source auto-update in `lib/routing/source_auto_update.py`; identifiers, hashes, commits, paths, counts and machine states remain unchanged.
- [x] Added RU/EN assertions for the shared API message helper and source auto-update report.
- [x] Kept legacy WARP assertions deterministic in EN while retaining explicit RU locale assertions.
- [x] Destructive component/self-removal PTY suite `tests/uninstall-pty.py` is registered in Integration CI and the test manifest.
- [x] Latest Integration/filesystem job passed on code HEAD `39ad54fd31f4d123f2c40f2eb26f7e8cd9fa5dfd`.
- [x] Cancelled Fast/static job was explicitly re-run; do not mark it PASS until the re-run concludes successfully.

#### Remaining source audit
- [ ] Finish exhaustive user-visible string scan across `modules/00–15`, `installer/`, `lib/`, `checks/` and `scripts/`, including rare rollback and API failure branches.
- [ ] Review direct subprocess/OS/Docker/Git/HTTP exception display sites; localize the operator-facing explanation while preserving useful upstream diagnostic detail.
- [ ] Add/complete RU/EN PTY assertions for each remaining interactive helper; preserve technical identifiers and exact typed safety phrases.
- [ ] Verify all ordinary confirmation prompts consistently show `[y/N]` and reject Cyrillic yes/no aliases.

#### Destructive-operation acceptance
- [x] Source-level contracts and isolated PTY fixtures are present for component removal and Server Deployment self-removal.
- [x] Latest Integration/filesystem job passed, including the registered uninstall PTY suite.
- [ ] Review the job log to confirm the uninstall PTY test step itself passed (not merely that the aggregate job succeeded).
- [ ] Run the destructive-flow suite once more locally in the target disposable VM before any real removal operation. Never test destructive flows against the working VPS.

#### SNI / loopback inbound runtime acceptance
- [x] Config Profile helper reported `Applied: ACTIVE` and recorded the protected backup listed above.
- [x] Operator confirmed Node and Internal Squad activation.
- [x] Supplied socket output showed Xray listening on `127.0.0.1:1443` and existing public `:443`.
- [ ] Independently verify Node Online/heartbeat in Remnawave.
- [ ] Verify `:1443` is not reachable from an external host and is not published by Host/subscription.
- [ ] Verify real client traffic via temporary HAProxy/MTProxyL bootstrap and PROXY protocol.
- [ ] Only after a separate acceptance decision, prepare the public TCP/443 cutover. No public Host reassignment or cutover is approved.

#### Clean VM acceptance
- [ ] Fresh disposable VM, Russian locale: install, configure, update, backup/restore, manage, uninstall.
- [ ] Fresh disposable VM, English locale: repeat the same lifecycle.
- [ ] Capture terminal screenshots/logs for color-capable PTY, `NO_COLOR=1` and `TERM=dumb`.
- [ ] Confirm persisted logs contain no ANSI escape sequences.

#### Current evidence boundary
The source/test updates are on branch `feature/mtproxyl-haproxy-nginx-inspector`, code HEAD `39ad54fd31f4d123f2c40f2eb26f7e8cd9fa5dfd`. Integration/filesystem passed. Fast/static was cancelled and has been re-run; its final status is pending. No clean-VM, live Panel API, external port exposure or end-to-end client traffic PASS is claimed.


## Verification update — 2026-12-12 (current PR #18)

### Exact starting checkpoint

- PR branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Starting HEAD for this update: `3fb407dfbe63953de957ff4022c79c3d0181892b`.
- PR #18 remains open, Draft and mergeable. No merge was performed.
- Workflow run [#48897923994](https://github.com/brusvv/server-deployment/actions/runs/48897923994): Integration/filesystem — PASS (job `150382090368`); Fast/static — CANCELLED while `Run fast/static suite` was in progress. This is neither a test failure nor a PASS.
- Migration fixture run [#48897923966](https://github.com/brusvv/server-deployment/actions/runs/48897923966) — PASS.
- The Integration job log explicitly contains `Destructive uninstall PTY safety tests passed.`; it also records PASS for the install CLI RU/EN PTY checks, MTProxyL runtime inspector, WEB read-only preflight and offline WEB renderer.

### Localization audit findings and changes in this batch

- The language dictionaries remain structurally aligned: `installer/lang/en.sh` and `installer/lang/ru.sh` each contain 223 unique keys, with no missing counterpart keys.
- The remaining direct diagnostic surfaces identified in `checks/mtproxyl-runtime-inspect.py` and `checks/mtproxyl-offline-render.py` are now being closed with localized report labels, operator-owned status messages and common failure prefixes. Technical values, protocol names, settings keys, paths, hashes and raw upstream command diagnostics remain literal where translation would reduce diagnostic value.
- RU/EN regression coverage is added to the corresponding runtime-inspector and offline-renderer tests, including the invalid-port and blocked-render paths.
- The source-string audit is still NOT complete. Continue through the remaining `checks/`, `lib/`, `scripts/`, module rollback branches and subprocess exception presentation; do not treat dictionary parity or targeted assertions as proof that all CLI messages are localized.

### Destructive PTY acceptance

- [x] Component removal and Server Deployment self-removal run in isolated PTYs with disposable filesystem fixtures and fake service/Docker commands.
- [x] Integration log explicitly confirms `Destructive uninstall PTY safety tests passed.` on the starting checkpoint.
- [ ] Repeat on a clean disposable VM before authorizing any real destructive operation.

### SNI loopback inbound

- [x] Operator-provided `ss` output showed Xray listening on `127.0.0.1:1443` and the existing public `*:443`, both owned by the same `rw-core` process.
- [x] Operator confirmed `Steal-Haproxy` is enabled in the same Internal Squads as `Steal`.
- [ ] Independently verify Node Online/heartbeat and read back Squad membership.
- [ ] Verify :1443 is not reachable externally and is not published by Host/subscription.
- [ ] Verify real client traffic through the temporary HAProxy/MTProxyL bootstrap and PROXY protocol.
- [ ] Public :443 cutover remains blocked pending all previous gates and separate explicit approval.

### Current evidence boundary

CI is mocked/local regression evidence only. No disposable-VM lifecycle, live Panel API scope enforcement, live HAProxy/PROXY negotiation, external port probe or client-traffic acceptance is claimed. No VPS, Panel profile, Host, firewall, service or public :443 changes were made by this update.


### Follow-up audit — Route Inspector, bootstrap manager and CI concurrency (2026-12-12)

- Extended the Domain Route Inspector's human-readable report localization: context limitations, route-decision explanations, DNS notes, report-check messages, Inbound/source labels, fallback labels, CLI help and error prefixes now use RU/EN output. Raw upstream/gRPC diagnostics and machine status/ID values are retained rather than rewritten.
- Added full-report localization assertions using `SD_LANGUAGE=ru_RU`, in addition to the existing quick-report checks. The JSON/report dictionaries are not rewritten by the rendering layer.
- Normalized the SNI bootstrap manager's locale detection to accept regional Russian locale values and added a guarded CLI error boundary, so expected file/configuration errors produce one localized diagnostic instead of an uncaught traceback.
- Removed duplicate entries in the MTProxyL runtime inspector's Russian maps, fixed a fixture newline escape, and removed a duplicate `py_compile` argument from `tests/ci-fast.sh`.
- Changed GitHub Actions concurrency from cancelling an in-progress run to leaving it running and queuing the newer run. The previous policy could cancel Fast/static while the suite was actively executing after every push. The next PR run will validate this behavior on the new HEAD.
- The full source-string audit is still open. Remaining review targets include less common helper/rollback branches under `checks/`, subprocess/API exception presentation and direct helper `--help` output. Do not mark the entire repository localization audit complete based on these focused changes.


### Follow-up audit — MTProxyL readiness and WEB preflight diagnostics (2026-12-12)

- Extended RU/EN output for the read-only MTProxyL WEB + Selfmask readiness command: summary labels, common expected/found messages, duplicate-domain and missing-section diagnostics, and `--help` descriptions.
- Extended the pinned MTProxyL WEB preflight's RU/EN output: report labels for topology, listeners, port reservations and systemd; operator-facing certificate, PROXY_PORT, DNS and ownership explanations; and all CLI help descriptions.
- Added RU/EN checks for regional `ru_RU` locale handling, localized blockers and help output. Technical setting names, service names, paths, port numbers, source hashes and raw upstream command diagnostics remain literal where that is necessary for remediation.
- The full repository localization audit remains open. Continue with direct command output and uncommon error/rollback branches in `checks/`, `lib/` and `scripts/`; raw vendor errors should retain the useful diagnostic while receiving a localized operator-facing explanation.


### MTProxyL diagnostic follow-up — 2026-12-12

- Completed a second pass over the MTProxyL WEB preflight report strings: added Russian explanations for the Telemt bootstrap/staged state, DNS agreement, listener ownership/count, private-port reservation, and config-bind checks. Removed duplicate fallback branches and duplicate mapping keys.
- Extended the WEB preflight RU test to assert the localized listener and port-reservation output, while keeping process names, ports, addresses and protocol identifiers visible as technical evidence.
- The readiness and WEB preflight tests now cover successful and blocked flows plus RU/EN help output and the regional `ru_RU` locale. The full audit across all CLI helpers and uncommon rollback failures remains open.


### Follow-up audit — HAProxy helper CLIs (2026-12-12)

- Localized the operator-facing CLI help and validation errors for `lib/haproxy_config.py` and `lib/haproxy_bootstrap_config.py`. The commands are invoked by the normal HAProxy and SNI bootstrap stages, so their stderr is visible during installation.
- Added `tests/haproxy-config-i18n.py` and registered it in the fast suite and test manifest. It exercises both helpers in RU/EN, including regional `ru_RU`, and verifies that invalid candidate generation leaves the target path absent.
- Machine identifiers, SNI hostnames, port numbers, file paths and PROXY protocol option names remain unchanged. The exhaustive audit remains open for uncommon helper and rollback diagnostics.


### Final CLI audit pass — HAProxy helpers and uninstall confirmation (2026-12-12)

- The two candidate-generation helpers used by HAProxy/SNI stages now localize their CLI descriptions, help text and primary validation errors. The new `tests/haproxy-config-i18n.py` covers RU/EN output and regional `ru_RU`; it is registered in the fast suite and test manifest.
- Corrected the component-removal confirmation in `modules/09-uninstall-components.sh`, which had remained English in the Russian branch. `tests/uninstall-pty.py` now asserts the exact RU/EN question and cancellation message, not merely a generic cancellation substring.
- No removal operation was executed outside the existing isolated PTY fixtures. The full audit remains open for rare rollback and external-tool failure messages.


### HAProxy helper fallback diagnostics — 2026-12-12

- Added a localized operator-facing context for unclassified filesystem/OS/encoding failures from the HAProxy candidate generator and SNI bootstrap config helper. The original exception detail remains appended for troubleshooting; known validation messages retain their more precise translations.
- Extended `tests/haproxy-config-i18n.py` with missing-source and invalid-UTF-8 settings cases to verify both the localized context and preserved underlying cause. These fixtures use temporary files only.
- This closes the fallback presentation gap for these two CLI helpers; it does not mean the repository-wide source localization audit is complete.

## Verification update — 2026-12-12 (current PR #18 HEAD)

### Exact checkpoint and CI

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Exact HEAD: `2f44182a40664fa345241fc6cb8f697327cc4c09`.
- PR #18 remains open, Draft and mergeable. No merge was performed.
- Shell checks PR run [#48964364606](https://github.com/brusvv/server-deployment/actions/runs/48964364606): Fast/static and Integration/filesystem are in progress. Do not mark the source batch CI PASS until both finish successfully on this exact SHA.
- Remnawave user migration fixture run [#48964364556](https://github.com/brusvv/server-deployment/actions/runs/48964364556): PASS.
- The previous Fast/static failure on HEAD `f05483dde39866766cffac0f15575110c65c3dc1` was a Python `NameError`: `Readiness.check()` called the missing `_localized_label()`. The original readiness checker was restored and the missing seven-line helper added in the follow-up diff; the checker’s main validation logic was retained.

### Localization and test changes in this continuation

- `installer/lang/en.sh` and `installer/lang/ru.sh`: 223 unique keys each; no missing counterpart keys or duplicate keys.
- `checks/mtproxyl-readiness.py`: fixed the missing label localizer; translated dynamic `... syntax` labels and common SNI/duplicate-domain/bind details.
- `checks/cascade-audit.sh`: normalizes locale detection for `ru_RU` and translates the remaining `-- routes --` section label.
- `checks/remnawave-container-audit.sh`: accepts regional Russian locale values rather than requiring exact `ru`.
- `checks/mtproxyl-web-preflight.py`: unexpected external-tool details now receive a Russian diagnostic context while preserving the original cause.
- `checks/mtproxyl-runtime-inspect.py`: a missing, symlinked or non-regular `settings.conf` now produces a localized operator explanation.
- `checks/mtproxyl-offline-render.py`: blocked candidate-generation errors now include localized HAProxy-candidate context and preserve the original exception.
- Added/extended regional-locale and negative-path regressions in `tests/cascade-audit-i18n.sh`, `tests/remnawave-container-audit.sh`, `tests/mtproxyl-readiness.py`, `tests/mtproxyl-web-preflight.py`, `tests/mtproxyl-runtime-inspect.py` and `tests/mtproxyl-offline-render.py`. Existing Integration/fast suite registration is reused; no CI test was removed or weakened.

### Remaining work and acceptance gates

- [ ] Obtain Fast/static PASS and Integration/filesystem PASS on the same exact HEAD `2f44182a...`.
- [ ] Continue the exhaustive source-level scan across `modules/00–15`, `installer/`, `lib/`, `checks/` and `scripts/`, prioritizing uncommon rollback and external-tool/API failure paths.
- [ ] Review remaining direct helper `--help` and stderr output; keep technical identifiers and useful vendor diagnostics intact but add localized operator context.
- [ ] Repeat component-removal and Server Deployment self-removal PTY tests on a clean disposable VM before authorizing real removal.
- [ ] Complete clean disposable-VM install/manage/update/backup/restore/uninstall in Russian and English.
- [ ] Verify colors on a PTY, plain output with `NO_COLOR=1` and `TERM=dumb`, and ANSI-free persisted logs.
- [ ] Independently verify Node Online/heartbeat, Internal Squad read-back, :1443 external inaccessibility, Host/subscription exposure and real traffic through HAProxy/MTProxyL with PROXY.
- [ ] Keep public Host and TCP/443 unchanged until runtime gates pass and a separate cutover is explicitly approved.

### Evidence boundary

The current updates are repository source/test changes only. They do not prove disposable-VM installation, live Panel API scope enforcement, actual HAProxy PROXY negotiation, external :1443 isolation or end-to-end client traffic. No VPS, Remnawave profile/Host, firewall, service or public :443 changes were made by this continuation.

## Verification update — 2026-12-12 (regional locale and HAProxy confirmation audit)

### Code checkpoint and CI evidence

- Source checkpoint before the documentation update: `1855ce5ca44fe9a1f1fd0416edd8d0c7cfa62ef9`.
- PR #18 remains open, Draft and mergeable. No merge was performed.
- Pull-request run [#48966820471](https://github.com/brusvv/server-deployment/actions/runs/48966820471) for `shell checks` is queued; no Fast/static or Integration/filesystem PASS is claimed for this exact source checkpoint yet.
- Remnawave user migration fixtures [#48966820398](https://github.com/brusvv/server-deployment/actions/runs/48966820398): PASS on the exact source checkpoint.
- Previous Integration attempt [#48966318120](https://github.com/brusvv/server-deployment/actions/runs/48966318120) reached and passed destructive uninstall PTY tests, but later stopped in the management-menu regional-locale fixture. The remaining test defect was double-escaped PTY newlines; the test was corrected in `6de5c00b40ea4eedb629ca530c775c86560e0f9a`. The current source checkpoint reruns the workflow.

### Localization and confirmation changes

- All 16 `modules/00–15` were scanned for exact `SD_LANGUAGE == "ru"` branches. No remaining exact Russian-only comparisons were found after normalization.
- The shared `lib/common.sh` message helper, installer bootstrap and second CLI resolver, management language loader, management startup, domain wizard, Remnawave user helper, routing-provider manager, Xray loopback inbound helper and pinned MTProxyL wrapper now recognize regional values beginning with `ru`. The eGamesAPI hand-off maps regional Russian values to the upstream-supported language key `ru`.
- Checks and helper diagnostics reviewed in this pass include cascade audit, Remnawave container audit, MTProxyL readiness/runtime inspector/WEB preflight/offline renderer and HAProxy bootstrap diagnostics. Regional-locale and failure-path regressions were added where a direct helper is independently executable.
- HAProxy's own `confirm_tty()` now follows the repository-wide `[y/N]` contract in both languages: only ASCII `y/yes` accepts; `n/no`, Enter, and Cyrillic aliases decline. Added `tests/haproxy-confirmation-ux.py`, which executes the real function in an isolated PTY across RU, RU_RU and EN, and registered it in the Integration runner and test manifest.
- Regional RU coverage was added to the management menu, domain wizard, install bootstrap, eGamesAPI prefill, Remnawave user helper, pinned MTProxyL wrapper, routing manager, Xray inbound manager and destructive uninstall PTY scenarios.
- Installer language dictionaries remain aligned at 223 keys per language with no missing counterparts or duplicate keys (verified earlier in this audit pass).

### Destructive-operation test evidence

- `tests/uninstall-pty.py` remains registered in Integration CI. The exact log for earlier successful Integration run [#48891585283](https://github.com/brusvv/server-deployment/actions/runs/48891585283) explicitly contains `Destructive uninstall PTY safety tests passed.`.
- The later regional uninstall case also reached deletion successfully in run [#48966084453](https://github.com/brusvv/server-deployment/actions/runs/48966084453), but its expected-prompt assertion originally compared only exact `ru`. The assertion was corrected to use the same `ru*` rule. Current exact-HEAD revalidation is pending.
- Component/self-removal tests continue to use temporary paths and fake service/Docker commands; they do not call production removal targets.

### Remaining source and acceptance work

- [ ] Obtain Fast/static PASS and Integration/filesystem PASS on the same exact current source SHA.
- [ ] Review any remaining direct third-party exception text in less frequently used helper/rollback paths. Preserve the underlying diagnostic while making the operator-facing context understandable in Russian.
- [ ] Finish clean disposable-VM lifecycle acceptance in Russian and English, including install, manage, update, backup/restore and uninstall.
- [ ] Verify colors on PTY, plain output with `NO_COLOR=1` and `TERM=dumb`, and ANSI-free persisted logs.
- [ ] Verify Node Online/heartbeat through Panel read-back.
- [ ] The operator confirmed that `Steal-Haproxy` is in the same Internal Squad(s) as `Steal`; this is operator-confirmed, not an independent API read-back.
- [ ] User-supplied `ss` output showed `127.0.0.1:1443` and the existing public `:443` both owned by `rw-core`. External inaccessibility of :1443 and Host/subscription exposure are not independently checked.
- [ ] Verify real traffic through temporary HAProxy/MTProxyL with PROXY sender/receiver agreement on a disposable or explicitly approved test path.
- [ ] Keep public Host and TCP/443 unchanged until all earlier gates pass and a separate cutover is approved.

### Evidence boundary

The current work modifies repository code, tests and documentation only. No VPS, Config Profile, Host, Internal Squad, firewall, running service, subscription or public :443 change was performed. No live HAProxy PROXY negotiation or end-to-end client traffic PASS is claimed.


## Consolidated readiness checkpoint — 2026-12-21

This checkpoint supersedes older dated status snapshots above where they conflict. It records repository/CI evidence only; it does not claim live VPS, disposable-VM, Panel, Node, firewall, or client-traffic acceptance.

### Integration baseline

- Integration branch: `feature/mtproxyl-haproxy-nginx-inspector`
- Integration HEAD at this checkpoint: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
- PR #18 remains OPEN / Draft / unmerged. Fast/static and Integration/filesystem CI passed together on this exact Integration HEAD in the previously recorded runs `50677656678` and `49966670309`.
- The historical Python UTF-8 PTY / MTProxyL `_localized_label()` regression and one-SHA CI gate are closed for this exact Integration HEAD. Documentation synchronization and runtime acceptance are separate remaining gates.

### Workstream status

| Workstream | Current PR / HEAD | Repository status | Remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` | Draft; exact-head Fast/static + Integration/filesystem PASS | Align acceptance docs; disposable-VM install/update/backup/restore/uninstall; native HAProxy/PROXY/client traffic; keep public :443 cutover separately gated |
| Ownership lifecycle | #35 / `03045291b1ced584a681f490b3bc9fc014dc31c5` | CI PASS; PR open | Two unresolved P1 runner trust-boundary findings must be fixed and re-reviewed before VM-01…VM-08 |
| Client Whitelist | #36 / `0f14aab239d8177e01cfad172ce9b7e2f8bd39d1` | Draft; CI PASS; no unresolved inline threads recorded | Cross-workstream transaction/recovery acceptance with Ownership |
| Backup / Restore | #32 / `9af8d63f2e45958e5578b393584b37282468d9cb` | Draft; CI PASS | Continue adversarial audit; Restore remains DISABLED until independent acceptance |
| Ownership + Whitelist candidate | #39 / `34f9f976865c24fc9d55ec5584d4d1b15bc8cc32` | Draft candidate; CI PASS; clean compare | Reconcile only after component PRs pass their own gates; do not merge automatically |
| Source Intelligence | #40 / `8b9e3cf09689d26c28d9ff7f01d8a48fa4a46149` | Draft; dedicated and shell CI PASS | Adversarial review; read-only isolated layer only; no feed activation or integration yet |
| Self-uninstall path safety | #41 / latest `093f90e3727003ecbfcddd58f79e13bba70c0c49` | Draft; prior integration PTY exposed stale fixture assumptions; updated fixture and newline handling; exact-head CI pending | Require exact-head Fast/static + Integration/filesystem PASS and adversarial review before considering P0 closed |

### Active P0/P1 gates

1. **P0 self-uninstall:** automatic state deletion is limited to canonical `/var/lib/server-deployment`; custom paths must fail closed. Symlink and mount-point guards must run before confirmation. PR #41 is not accepted until both CI jobs pass on one exact HEAD and the deletion-target review is complete.
2. **P0 acceptance documentation:** this checkpoint synchronizes the three installer/HAProxy acceptance documents. Historical evidence remains historical; it is not upgraded into a live runtime PASS.
3. **P1 Ownership runner trust:** unresolved review findings require (a) authentication of the entrypoint before its code executes, via a separately trusted launcher/verification boundary, and (b) pinned source-under-test loading that rejects bytecode and preloaded-module substitution. CI alone cannot close real-systemd behavior.
4. **P1 lifecycle runtime:** no Ownership VM-01…VM-08 run until both P1s are fixed, exact-head CI passes, the runner is adversarially reviewed, and a separate operator authorization is given.
5. **P1 Client Whitelist / Backup:** transaction, recovery, ownership and cross-workstream behavior remain subject to review; Backup/Restore Restore remains disabled.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes are authorized by this checkpoint.
- Keep `XRAY_SEND_PROXY=0`.
- Keep public `:443` and existing Hosts unchanged. The final HAProxy `:443` cutover remains a separate post-acceptance operation.
- Disposable-VM acceptance must precede any VPS acceptance. A VPS run must use a separate, explicitly approved plan and maintenance window after the disposable-VM evidence is reviewed.
- Never treat a green mocked/CI suite as proof of systemd manager behavior, external port isolation, Panel API scope enforcement, or end-to-end client traffic.


## Consolidated architectural readiness checkpoint — 2026-12-21 (current PR/CI evidence)

This checkpoint supersedes earlier dated status entries where they conflict. It records GitHub repository, static review, and CI evidence only. It does **not** claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Integration baseline

- Integration branch: \`feature/mtproxyl-haproxy-nginx-inspector\`
- Integration HEAD before this documentation-only checkpoint: \`bd7e1519049b4ef703b68be26b1781bfd5450130\`
- PR #18 remains OPEN / Draft / unmerged.
- Fast/static and Integration/filesystem CI passed together on the immediately previous Integration HEAD \`bd7e1519049b4ef703b68be26b1781bfd5450130\` (push run \`50684468922\`).
- Historical Python UTF-8 PTY / MTProxyL \`_localized_label()\` regression and one-SHA CI gate remain closed for the corresponding Integration code. This documentation refresh does not claim that public listener cutover or runtime acceptance has occurred.

### Workstream status

| Workstream | Current PR / HEAD | Repository / review status | Exact remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / \`bd7e1519049b4ef703b68be26b1781bfd5450130\` before this docs update | Draft; latest pre-doc Integration CI PASS | Disposable-VM RU/EN install/update/backup/restore/uninstall; native HAProxy and PROXY sender/receiver; Node heartbeat; actual client traffic; explicit public :443 cutover approval |
| Ownership lifecycle + VM Runner | #35 / \`9c4b5df1ba567b93e64fe2a443ae86a90a765fa2\` | Ready for review; Fast/static + Integration/filesystem PASS on push and PR; all inline review threads resolved | VM-01…VM-08 NOT_RUN. Runner pin: \`4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8\` / tree \`5f3f461eba96efd541d35b921a10354190103a12\`. Before execution: separate user authorization and verified disposable Ubuntu 24.04 VM. |
| Client Whitelist transactional lifecycle | #36 / \`708154cdb12e7249480d4ebd2105948ea337dc65\` | Draft; Fast/static + Integration/filesystem and dedicated Candidate regressions PASS on both push and PR; no unresolved inline threads | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed |
| Ownership + Client Whitelist candidate | #39 / \`34f9f976865c24fc9d55ec5584d4d1b15bc8cc32\` | Draft; shell + Candidate workflows PASS on push and PR; post-sync recovery P1 review thread resolved | Final reconciliation after component PR acceptance; no merge performed |
| Backup / Restore transaction lifecycle | #32 / \`9af8d63f2e45958e5578b393584b37282468d9cb\` | Draft; CI PASS; no unresolved inline review threads | Further adversarial review and isolated acceptance. Restore remains explicitly DISABLED and is not imported by the CLI/menu/action registry. |
| Source Intelligence quality layer | #40 / \`e5129a74e43b798cc0d063a63c61faf3786c5b5d\` | Draft; dedicated Source Intelligence workflow PASS on PR; Fast/static + Integration/filesystem PASS on push and PR; no unresolved inline threads | Remains read-only. No feed fetching, scheduled refresh, persistence, policy activation, or Whitelist/Server Guard integration is enabled. |
| Self-uninstall deletion boundary | #41 / \`3684280d8d8489b7e2c7b96273570395272e\` | Draft; Fast/static + Integration/filesystem PASS on push and PR | Disposable-VM uninstall acceptance only after the complete lifecycle safety gate. No production uninstall is authorized. |

### Ownership Runner trust gates — static acceptance

The two previously blocking P1 findings on PR #35 were fixed and the review threads resolved after exact-head CI and code review:

1. Entrypoint execution is now performed by a separately installed root-owned launcher. It verifies the clean canonical harness checkout, pinned HEAD/tree, entrypoint/support file paths and bytes before compiling/executing the entrypoint. The runbook no longer directs operators to invoke the mutable entrypoint scripts directly.
2. Source-under-test loading installs a dedicated importer for the \`routing\` and \`ownership\` namespaces. It purges preloaded modules, rejects worktree/source byte mismatch against the pinned Git object, compiles the verified Git source bytes directly and does not consult \`.pyc\` caches. Adversarial fixtures cover timestamp-valid poisoned caches and preloaded module substitution.

These are static trust-boundary and fixture results only. They do not prove the real systemd PID 1 state machine or replace VM-01…VM-08. The separate VM run remains NOT_RUN until the user authorizes it.

### Client Whitelist adversarial hardening

PR #36 now opens candidate inputs and persisted candidates with \`O_NONBLOCK\` in addition to \`O_NOFOLLOW\`/close-on-exec flags. The regression creates FIFO fixtures for both paths and requires an immediate fail-closed CandidateError under a subprocess timeout. Exact-head Candidate and main CI workflows are green on \`708154c…\`.

### Backup / Restore safety boundary

- Backup creation, journal reconciliation and archive validation remain enabled subject to the existing plan/digest and explicit TTY confirmation gates.
- Restore Apply remains disabled in \`modules/07-backup.sh\`; the UI/action registry does not expose the Restore executor.
- The executor and publication primitives remain disconnected from the production CLI/menu. Its tests are offline/disposable fixtures, not a live Restore acceptance.
- Do not enable Restore until the separate transaction, restart-recovery, rollback and hostile-filesystem acceptance plan is completed and reviewed.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes were performed by this checkpoint.
- Keep \`XRAY_SEND_PROXY=0\`.
- Keep existing public \`:443\` listener and Remnawave Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. The requested later VPS test must use a separate runbook, explicit maintenance window, pre-change snapshot/backup, operator-confirmed rollback path and a final go/no-go decision. CI green is not runtime proof.


## Consolidated readiness checkpoint — 2026-12-21 (CI and review refresh)

This checkpoint supersedes earlier status snapshots where they conflict. It records repository and CI evidence only. It does not claim disposable-VM, VPS, Panel, Node, firewall, or client-traffic acceptance.

### Exact-head CI and review status

| Workstream | PR / exact HEAD | Current repository evidence | Remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `f34e8450cdf3c9ce4bddfbeea04d1ade61104481` | Push and PR shell checks PASS; Remnawave user migration fixtures PASS | Complete disposable-VM runtime/cutover acceptance; no public :443 changes yet |
| Ownership lifecycle + VM runner | #35 / `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | Push and PR shell checks PASS; all 11 review threads resolved | Runbook-prepared disposable Ubuntu 24.04 VM acceptance; still NOT_RUN |
| Client Whitelist | #36 / `708154cdb12e7249480d4ebd2105948ea337dc65` | Push and PR shell checks PASS; push and PR Client Whitelist candidate regressions PASS; no inline review threads | Integration/recovery acceptance with Ownership |
| Ownership + Client Whitelist candidate | #39 / `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | Push and PR shell checks PASS; push and PR candidate regressions PASS; post-sync recovery review thread resolved | Keep candidate separate until component-level acceptance is complete |
| Backup / Restore | #32 / `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | Push and PR shell checks PASS | Continue backup/restore adversarial review; Restore remains DISABLED |
| Source Intelligence | #40 / `e5129a74e43b798cc0d063a63c61faf3786c5b5d` | Push and PR shell checks PASS; PR Source Intelligence workflow PASS; push Source Intelligence workflow was cancelled during a newer update | Adversarial review; read-only isolated layer only, no source-feed activation |
| Self-uninstall safety | #41 / `3684280d8d8489b7e2c7b96273570395272e382e` | Push and PR runs both PASS for Fast/static and Integration/filesystem; no open review threads | P0 source/fixture fix is CI-validated; no destructive VM/VPS uninstall has been performed |

### P0/P1 closure state

- **P0 self-uninstall path boundary:** CI-validated on the exact #41 HEAD above. Automatic state deletion is restricted to canonical `/var/lib/server-deployment`; custom paths fail closed. Symlink and mount-point guards execute before the interactive confirmation. The PTY fixture exercises canonical deletion through an intercepted `rm` and verifies that custom state paths are preserved. This is source/test validation, not live uninstall acceptance.
- **P0 one-SHA CI for Integration:** PASS on the current #18 HEAD above for the shell workflow and the Remnawave migration fixture workflow. Historical Python UTF-8 PTY / MTProxyL localization fixes remain covered by this suite.
- **P1 Ownership runner trust boundary:** both previously raised P1 review threads are resolved on #35. The runbook pins harness commit `4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8` / tree `5f3f461eba96efd541d35b921a10354190103a12`, installs a root-owned trusted launcher, and requires `/usr/bin/python3 -I -S -B`. The launcher authenticates entrypoint bytes before executing them; the source-under-test importer purges preloaded `routing`/`ownership` modules and compiles verified Git source bytes instead of using `.pyc`.
- **P1 Client Whitelist post-sync recovery:** the candidate #39 review thread is resolved. Exact candidate CI (shell plus dedicated candidate regressions) is green on the current HEAD.
- **VM lifecycle acceptance:** still NOT_RUN. The CI and local adversarial fixture suite do not prove systemd PID 1 behavior, reboot recovery or real unit read-back.

### Runtime and VPS boundary

- No disposable VM or VPS was operated during this update.
- No production systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener was changed.
- Keep `XRAY_SEND_PROXY=0`; keep the current public `:443` listener and Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. Treat VPS acceptance as a separate maintenance operation with its own backup, rollback and explicit scope. A green GitHub Actions run is not permission or evidence for production changes.
- Backup/Restore Restore stays disabled until its independent acceptance criteria are met.


## Unified workstream readiness checkpoint — 2026-12-21 (exact-head CI)

This checkpoint supersedes earlier dated status entries where they conflict. It records GitHub repository, static review, and CI evidence only. It does NOT claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Integration baseline

- Integration branch: feature/mtproxyl-haproxy-nginx-inspector.
- Integration HEAD before this documentation-only refresh: 13fde35b3d543e161cbde13dd4245c7a29db2125
- PR #18 remains OPEN / Draft / unmerged.
- Fast/static and Integration/filesystem passed together on this exact pre-refresh Integration HEAD in push and PR workflows (run 50688469788).
- The historical Python UTF-8 PTY / MTProxyL _localized_label() regression and one-SHA CI gate remain closed for the current Integration code.
- This refresh does not claim that public listener cutover, WEB enablement, live Panel mutation or client runtime acceptance has occurred.

### Workstream status and exact accepted CI checkpoints

| Workstream | PR / exact code HEAD | CI and review status | Remaining acceptance |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / 13fde35b3d543e161cbde13dd4245c7a29db2125 before this docs refresh | Draft; exact-head Fast/static + Integration/filesystem PASS (push + PR) | Disposable-VM RU/EN install/update/backup/restore/uninstall; native HAProxy and PROXY sender/receiver; Node heartbeat; actual client traffic; explicit public :443 cutover approval |
| Ownership lifecycle + VM Runner | #35 / d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | Ready for review; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | VM-01…VM-08 NOT_RUN. Harness runner pin: 4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8 / tree 5f3f461eba96efd541d35b921a10354190103a12. Separate user authorization and verified disposable Ubuntu 24.04 VM required before execution. |
| Client Whitelist transactional lifecycle | #36 / 708154cdb12e7249480d4ebd2105948ea337dc65 | Draft; Fast/static + Integration/filesystem and dedicated Candidate workflow PASS on push and PR; zero unresolved inline review threads | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed |
| Ownership + Client Whitelist reconciled candidate | #39 / 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Draft; main Fast/static + Integration/filesystem PASS on push and PR; Candidate filesystem workflow PASS on push and PR; zero unresolved inline review threads | Final reviewed reconciliation only after component PR acceptance; remains unmerged |
| Backup / Restore transaction lifecycle | #32 / d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0 | Draft; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Continue hostile-filesystem, transaction/recovery and rollback acceptance. Restore remains explicitly DISABLED and is not exposed by production CLI/menu/action registry. |
| Source Intelligence quality layer | #40 / e5129a74e43b798cc0d063a63c61faf3786c5b5d | Draft; dedicated Source Intelligence workflow PASS on PR; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Read-only isolated layer only. No feed fetching, scheduled refresh, persistence, policy activation, or Whitelist/Server Guard integration is enabled. |
| Self-uninstall deletion boundary | #41 / 3684280d8d8489b7e2c7b96273570395272e | Draft; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Disposable-VM uninstall acceptance only after complete lifecycle safety gates. No production uninstall is authorized. |

### Ownership Runner trust boundary — P1 disposition

The two previously blocking P1 findings on PR #35 were fixed, independently exercised by adversarial fixtures, and their review threads resolved:

1. Entrypoint authentication before execution: every protected preflight/runner entrypoint is invoked through a separately installed root-owned launcher. The launcher checks the clean canonical harness checkout, pinned HEAD/tree, no-follow file metadata, and exact entrypoint/support bytes from the pinned Git object before compiling/executing the entrypoint. The Fast/static CI smoke test now uses that same launcher and isolated Python invocation.
2. Pinned source-under-test loading: the runner purges preloaded routing/ownership modules and installs a custom importer. Every tested source file is checked against its exact pinned Git blob, compiled directly from those bytes, and never loaded from .pyc. Adversarial fixtures create timestamp-valid poisoned caches and preloaded modules, then assert only pinned source is executed.

These results close the source-level runner trust findings on the current reviewed code. They do NOT prove the actual systemd PID 1 state machine or replace VM-01…VM-08. Those scenarios remain NOT_RUN pending separate user authorization and actual execution in a disposable Ubuntu 24.04 VM.

The #39 reconciled candidate now includes the same trusted runner, launcher, source importer, CI registration and adversarial tests as #35. Its VM runbook routes every VM-01…VM-08 side effect through the trusted launcher and runner; old direct source_auto_update.py mutation examples have been removed from the scenario instructions. Only independent read-only systemd observations remain manual.

### Client Whitelist adversarial disposition

PR #36 and the reconciled #39 candidate both contain the FIFO hardening:
- candidate input and persisted-candidate read-only opens use O_NONBLOCK with O_NOFOLLOW/close-on-exec;
- adversarial tests create FIFO paths for both input and persisted candidate;
- tests require prompt fail-closed CandidateError under a subprocess timeout rather than a blocked reader.

The dedicated Candidate workflow and main shell/filesystem workflows pass on the exact component/candidate heads above.

### Backup / Restore safety boundary

- Backup creation, journal reconciliation, archive validation and staged Restore executor primitives are implemented in isolated source/test code.
- The production Restore Apply path remains intentionally disabled pending independent transactional acceptance and explicit CLI enablement.
- The current CLI message no longer claims the staged rollback implementation is missing; it accurately says Restore is disabled pending separate acceptance and enablement.
- Do not expose Restore in the CLI/menu/action registry or change its disabled gate as part of this checkpoint.

### Source Intelligence safety boundary

- The Source Intelligence layer remains isolated and read-only.
- source_revision validation now rejects C0 controls and DEL (U+007F), with an explicit regression fixture.
- No upstream fetcher, scheduling, persistence, automatic baseline refresh, policy activation or Whitelist/Server Guard connection is enabled.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes were performed by this work.
- Keep XRAY_SEND_PROXY=0.
- Keep existing public :443 listener and Remnawave Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. The requested later VPS test must use a separate runbook, explicit maintenance window, pre-change snapshot/backup, operator-confirmed rollback path and final go/no-go. CI green is not runtime proof.



## Consolidated readiness checkpoint — 2026-12-21 (current exact-head evidence)

This checkpoint supersedes earlier workstream HEAD and CI tables in this document. It records GitHub repository, source-review and fixture/CI evidence only. It does NOT claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Exact workstream status

| Workstream | PR / exact code HEAD | Exact-head CI and review evidence | Remaining acceptance |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged. Push shell 50706649326 PASS; PR shell 50706653341 PASS; migration fixtures 50706653365 PASS. Fast/static and Integration/filesystem pass on push and PR. Base remains `feature/sni-cutover-manager-design`; inspect before integration. | Disposable-VM RU/EN install/update/backup/restore/uninstall; effective Nginx include-context; live Panel API and WARP; HAProxy parse/reload/client traffic; Node heartbeat; AUD-18 interruption/resume evidence; explicit public :443 cutover approval. |
| Ownership lifecycle + VM Runner | #35 / d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | Push shell 50689324449 PASS; PR shell 50689329307 PASS; 11 review threads, 0 unresolved. | VM-01…VM-08 remain NOT_RUN. Runner pin: 4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8 / tree 5f3f461eba96efd541d35b921a10354190103a12. Separate user authorization and verified disposable Ubuntu 24.04 VM are still required. |
| Client Whitelist | #36 / 708154cdb12e7249480d4ebd2105948ea337dc65 | Push/PR shell 50687699586 / 50687704853 PASS; push/PR candidate tests 50687699572 / 50687704832 PASS; 0 unresolved threads. | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed. |
| Ownership + Client Whitelist candidate | #39 / 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Push/PR shell 50690462348 / 50690575293 PASS; push/PR candidate tests 50690462323 / 50690575315 PASS; 1 thread, 0 unresolved. | Remains an unmerged candidate on its separate candidate base; it does not replace the Integration branch. |
| Backup / Restore | #32 / `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged. Push shell 50705848894 PASS; PR shell 50705853440 PASS; 0 unresolved review threads. | Continue hostile-filesystem and full application recovery acceptance. Restore Apply remains DISABLED; staging journal hardening does not prove DB/volume/application recovery. |
| Source Intelligence | #40 / 3189e9c725e639284c1a50fc22fb17868749ec40 | Push/PR Source Intelligence 50691242377 / 50691246323 PASS; push/PR shell 50691242383 / 50691246335 PASS; 0 review threads. | Isolated, offline, read-only quality layer only. No feed fetching, scheduling, persistence, policy activation, or Whitelist/Server Guard integration. |
| Self-uninstall deletion boundary | #41 / 3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc | Push/PR shell 50691203886 / 50691207885 PASS; both Fast/static and Integration/filesystem; 0 review threads. | Source/test P0 boundary CI-validated. Destructive disposable-VM uninstall acceptance remains NOT_RUN. |

### Source-level gates now closed

- **Uninstall P0 (#41):** automatic state deletion is restricted to canonical /var/lib/server-deployment; custom paths fail closed. Symlinked path components and mount-point targets are rejected before confirmation. PTY fixtures exercise canonical deletion through an intercepted rm, custom-path refusal, mount-point refusal and confirmation behavior. This is not live uninstall acceptance.
- **Ownership Runner P1 (#35):** both prior P1 review findings are resolved. Protected entrypoints require the separately installed root-owned launcher, pinned harness identity and exact entrypoint/support bytes before execution. The source-under-test importer rejects bytecode/preloaded-module substitution and compiles source bytes matching pinned Git objects. Adversarial fixtures and exact-head CI pass. This does not prove systemd PID 1 behavior.
- **Client Whitelist recovery P1 (#39):** recovery recognizes only the exact original pre-sync checkpoint or a candidate-bound durable post-sync ACTIVE checkpoint with the immutable original disable baseline. Post-sync recovery performs read-only Panel read-back and does not repeat the mutating lifecycle transaction. The review thread is resolved and candidate CI is green.
- **Integration guard contracts (#18):** Server Guard fixture covers public :443, loopback :1443 and a third non-default inbound, and compares the entire rendered Config Profile after normalizing only routing.rules. DNS, policy, observatory, stats, API, inbounds and outbounds are included in the preservation fixture. nftables fixture checks no INPUT chain/hook and no IPv6 rule/hook. Installer profile contracts distinguish optional-stage status 10 (SKIPPED) and 11 (WARNING); either prevents a fully-deployed success message. All tests are offline/mock/source fixtures and do not mutate a live Config Profile, kernel firewall or service.
- **HAProxy HTTP redirect lifecycle (#18):** the candidate helper now removes only known managed HTTP/ACME rules when redirect is disabled, preserves unknown operator redirect rules, and removes the ACME backend only when its sole server directive exactly matches the expected host and port. Offline fixtures cover disable/re-enable idempotency, operator-rule preservation, and foreign/custom backend preservation. This does not apply or reload an active HAProxy configuration.
- **Source Intelligence parser (#40):** bounded input is parsed by streaming line iteration rather than materializing a splitlines() list; CR-only line endings are covered. The layer accepts supplied bytes only and remains disconnected from policy activation.
- **Backup / Restore (#32):** Backup create/list/validation is covered by CI. Restore Apply stays disabled. The production action registry exposes backup create/list only; direct Restore invocation fails closed before destination mutation. The staged Restore executor remains unaccepted.

### What remains before runtime testing

1. Review exact source and harness pins, current PR refs and the prepared runbooks.
2. Execute Ownership VM-01…VM-08 only in a verified disposable Ubuntu 24.04 VM, through the trusted launcher, after a separate explicit authorization. Preserve digest-bound evidence and review every PASS / FAIL / BLOCKED / NOT_RUN.
3. Complete the applicable disposable-VM installer and MTProxyL/HAProxy/PROXY matrix, including rollback, before any VPS test. Restore remains disabled unless its independent ADR and hard-reset acceptance gates are separately satisfied.
4. Only after disposable-VM evidence is reviewed, prepare the VPS acceptance window using a fresh read-only host inventory, verified provider snapshot/backup, explicit scope, operator-confirmed rollback path and final go/no-go.
5. The VPS test has NOT_RUN. No VPS or VM operation was performed by this checkpoint.

No PR was merged. No production systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener was changed. Keep XRAY_SEND_PROXY=0; keep the current public :443 listener and Remnawave Hosts unchanged. CI PASS is not runtime proof or authorization for production changes.

## Current source and runtime checkpoint — 2026-12-21 (supersedes earlier PR #18 snapshots)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `e1cbb9fbfb109845b86a5d29adae6f7cbfb4a0a4` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push run `50699255284`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50699260526`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures `50699260611`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

Source-level disposition:
- **AUD-01:** the direct adapter helper reports `NOT_CONFIGURED` and exits with status 10; it is not presented as completed network configuration. Standard install profiles do not include this manual adapter stage. Operator configuration and runtime evidence remain pending.
- **AUD-02:** ordinary validation is explicitly diagnostic. An opt-in strict service gate requires an explicit `SD_REQUIRED_SERVICES` list and fails closed for empty, malformed, missing or inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains environment-specific and pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile and shared managed-state writes, and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; disposable live Panel acceptance remains pending.
- **AUD-15:** clearing redirect domains removes only helper-owned HAProxy redirect/ACME rules. Backend deletion/edit requires the explicit ownership marker and exact managed server shape; legacy/unmarked or foreign backend sections are preserved. IPv6 and enable/disable/re-enable regressions pass; real HAProxy parse/reload/runtime acceptance remains pending.
- **AUD-16:** a missing MTProto default route produces a controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static CI.
- **AUD-19:** the pinned eGamesAPI menu rejects Caddy in this managed workflow before initial install and before either destructive reinstall path. Nginx remains the only supported managed backend. Patcher/unit/TTY source fixtures pass; no real eGamesAPI install/reinstall was executed.
- **Still OPEN/PENDING P1:** AUD-03 (application-level restore proof), AUD-06 (fully reproducible Latest/Pinned/Custom dependency selection), AUD-10 (effective Nginx include/hardening acceptance), AUD-11 (disposable live Panel API token acceptance), AUD-14 (Node rollout proof), AUD-18 (partial eGamesAPI install resume/recovery).
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model/review question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload, or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription, or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic, or production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI Nginx install/reinstall; effective Nginx include-context check; live Remnawave Panel token and WARP profile tests; Node rollout/heartbeat and actual client traffic; HAProxy configuration parse/reload and redirect lifecycle. VM-01…VM-08 have not been run.

## Current source/runtime checkpoint — 2026-12-21 (AUD-18 re-entry mitigation; exact #18 HEAD)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `8ecb9f35fc74547826b6741372d6f82e48b83868` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push run `50701475747`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50701481478`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50701481489`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The new read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Any found state, or an unavailable/incomplete Docker inventory, returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It does not stop containers, remove directories/volumes, change Compose files, or mutate Panel objects.
  
Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, stopped containers, retained DB volume, Docker daemon unavailable and container inventory failure; PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head CI is green above.
  
**Not implemented:** automatic resume, phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; it is not presented as completed network configuration. Operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile/shared managed-state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel acceptance pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; backend edits/removal require an explicit ownership marker and exact managed shape. Legacy/foreign sections are preserved. IPv6 and toggle regressions pass; real HAProxy parse/reload pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall paths. No live install/reinstall was executed.
- **AUD-18:** unsafe retries after partial eGamesAPI setup are now blocked before upstream installer execution. The fresh-install-only gate is source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 fully reproducible Latest/Pinned/Custom dependency selection; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume and full recovery matrix.
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 remains a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic or production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI clean install plus interruption/resume matrix; effective Nginx include-context check; live Remnawave Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy config parse/reload/redirect lifecycle. VM-01…VM-08 have not been run.

## Current exact-head checkpoint — 2026-12-21 (AUD-18 adversarial re-entry coverage)


| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `0df8be42d49573a9a295e3f3f5a8545bc5fd11e7` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50702553137`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50702557970`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50702558047`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Existing state, a symlinked root, or an unavailable/incomplete Docker container or volume inventory returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It performs no cleanup, restart, compose, volume deletion, or Panel mutation.

Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, symlinked Compose root, stopped containers, retained DB volume, Docker daemon unavailable, failed container inventory and failed volume inventory. PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head push/PR CI and migration fixtures pass.

**Not implemented:** automatic resume, a phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Runtime acceptance pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; foreign/unmarked sections are preserved. Source regressions pass; HAProxy runtime pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall. No live install executed.
- **AUD-18:** unsafe retries are source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 reproducible Latest/Pinned/Custom dependencies; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume/full recovery matrix.
- **Open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI clean install plus interruption/resume matrix; effective Nginx include-context check; live Remnawave Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy config parse/reload/redirect lifecycle. VM-01…VM-08 have not been run.

## Backup/Restore exact-head checkpoint — 2026-12-21 (PR #32)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `ee6919763896118f28787085d7d29dc2ba4316ac` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged, based on `feature/mtproxyl-haproxy-nginx-inspector`.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-03 disposition remains OPEN.** PR #32 adds source-level recovery hardening for the Backup operation journal: published staging artifacts are opened via a pinned directory/file descriptor with `O_NOFOLLOW|O_NONBLOCK`; the file must be regular, owned and have an expected link count; a post-publication two-link crash window is accepted only when staging and final archive are the same device/inode. SHA-256 is streamed in 1 MiB chunks with a 1 GiB cap and before/after `fstat` signature comparison. Staging is removed using directory-relative operations only after the open FD and named entry still match the recorded signature. Unsafe, oversized, symlink, FIFO or digest-mismatched staging remains untouched and the operation is recorded as `ambiguous`, not `verified`.

Regression fixtures cover the legitimate hard-link publication crash, sparse oversized staging, symlink replacement with outside sentinel preservation, FIFO without blocking, digest mismatch, and Restore-vs-Backup operation ID separation. Exact-head push/PR CI passes above.

**What this does not prove:** the archive remains a configured application/config-file backup. Docker volumes, database data, Let's Encrypt state, firewall and full VPS recovery are excluded. There is still no accepted end-to-end application restore or live Restore Apply. `Restore Apply` remains DISABLED.

Safety/runtime boundary:
- Restore Apply remains DISABLED; no destination restore, Panel mutation, VPS operation, VM acceptance, service restart or public listener change was performed.
- No Docker volume/database restoration is implied by these archive/journal tests.
- `XRAY_SEND_PROXY=0` remains required. Public `:443`, existing Remnawave Hosts/Profiles, firewall/nftables and client subscriptions remain unchanged.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required: isolated disposable-VM restore matrix, interruption/restart/recovery evidence, explicit rollback acceptance, database and Docker-volume recovery design, certificate/firewall/application health proof. None of these operational tests has been run.

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50706649326`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50706653341`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50706653365`: PASS.
- Review threads: 0 unresolved.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged; Restore Apply remains DISABLED.

**AUD-06 — source reporting corrected; dependency reproducibility remains OPEN.** The pinned eGamesAPI audit now accurately says that image references, local image IDs and available RepoDigests are displayed in console output only; no durable dependency lock/manifest is written yet. EN/RU regression tests cover that wording. The current pinned upstream Compose still contains mutable refs including `remnawave/backend:3`, `remnawave/subscription-page:latest` and `remnawave/node:latest`; the install flow also relies on a mutable upstream branch fallback in one path and apt package repositories without a version snapshot. The upstream script Git commit pin is not a lock for container image digests or OS package versions. MTProxyL is stronger: its release resolver maps a release to immutable commit plus SHA-256 archive, but that does not create one cross-component Latest/Pinned/Custom policy or persistent install manifest.

No image tags, apt package versions, production Compose files or live running containers were changed. Full AUD-06 closure still requires an explicit policy for Latest/Pinned/Custom per component, trusted version resolution, digest pinning, a durable pre-install dependency manifest and verification that the installed container image digests match that manifest.

**AUD-03 remains OPEN.** PR #32 adds a descriptor-bound, bounded staging journal recovery hash: `O_NOFOLLOW|O_NONBLOCK`, regular-file/owner/link checks, 1 MiB streaming SHA-256 chunks, 1 GiB cap, before/after `fstat` comparison, hard-link identity verification after publication, and directory-relative unlink of the verified operation-owned staging name. Symlink/FIFO/oversized/mismatched staging is preserved and recorded `ambiguous`, not `verified`. Tests cover those paths and the legitimate hard-link crash window. This does not restore databases, Docker volumes, Let's Encrypt state, firewall or full VPS/application state. Restore Apply stays DISABLED.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No VPS operation, maintenance-window change, live Panel mutation, eGamesAPI installation/reinstallation, HAProxy/Nginx reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI install plus interruption/resume matrix; effective Nginx include-context; live Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy parse/reload and redirect lifecycle; full Backup/Restore app/database/volume recovery design. VM-01…VM-08 have not been run.

## Stacked-PR dependency note — 2026-12-21

PR #18 is intentionally based on `feature/sni-cutover-manager-design` (PR #17), following the linear dependency stack #16 → #17 → #18. This is not a base mismatch. Downstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch. Exact-head CI at `d9cd137351f4fb629947441eaedacd55ac1b2005`: push 50707113069 PASS, PR 50707119030 PASS, migration fixtures 50707119091 PASS.

## Exact-head integration checkpoint — 2026-12-21

| Workstream | Exact head | GitHub status | Push/PR evidence |
|---|---|---|---|
| Integration #18 | 510acd4f2abc9fc1146676d60a62599d6e1f3bf2 | OPEN / Draft | Fast/static PASS; Integration/filesystem PASS; migration fixtures PASS |
| Ownership #35 | d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | OPEN; mergeable=true / clean after two-parent Integration sync 9e5e9f7; push/PR shell checks PASS | shell checks PASS; 11 review threads, all resolved |
| Client Whitelist #36 | b52710deb47b32c0f5519d169688d54691d5716b | OPEN / Draft | shell and candidate regressions PASS on push and PR |
| Candidate #39 | 36274d560d04f95c98cd6dc6e85aff9207d6f21e | OPEN / Draft | shell and candidate regressions PASS on push and PR |
| Backup/Restore #32 | 8c496d86d9729ebd71566e9b6fbc287398f86f95 | CLOSED / MERGED | Restore Apply DISABLED |
| Source Intelligence #40 | 64e8c4c96cca9e0a33fb95aab5d710f9126365ef | OPEN / Draft | Source Intelligence + Fast/static PASS; integration job PASS on push and PR |
| Uninstall #41 | 1b7418f02d36f3a3b166b530f89df1595db2cf99 | CLOSED / MERGED | no production uninstall executed |

## Source finding disposition

- AUD-01 / AUD-02: source gates implemented; manual hand-off and strict service semantics are fail-closed; runtime acceptance pending.
- AUD-03: archive/journal/publication primitives hardened; full app/DB/Docker volume recovery unproven; Restore Apply DISABLED.
- AUD-06: cross-component Latest/Pinned/Custom, image digest/package pinning and durable install manifest remain OPEN.
- AUD-10 / AUD-11 / AUD-14: effective Nginx include-context, disposable live Panel token test and Node rollout evidence remain ACCEPTANCE REQUIRED.
- AUD-12 / AUD-13: WARP source journal/read-back/recovery and mocked fault cases implemented; live Panel tests pending.
- AUD-15: ownership-marker cleanup and foreign ACL/backend adversarial regressions pass exact #18 CI; HAProxy runtime acceptance pending.
- AUD-18: source re-entry mitigation exists; disposable VM interruption/resume matrix pending.
- #40 source fix: C1 control characters are rejected at both manifest and runtime revision boundaries; tests cover U+007F, U+0080 and U+009F.

#39 unique recovery invariant: tests/source-update-recovery-lock.py must survive future workstream reconciliation. It tests recovery after Panel lifecycle mutation has completed, live read-back reconciliation without re-running the mutation, forged baseline rejection, conflict-to-recovery-required, and resource-lock ordering.

CI remains source/static/mock/filesystem evidence only. No operational acceptance is implied by these results.
