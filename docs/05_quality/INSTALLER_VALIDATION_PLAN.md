> **Current checkpoint — 2027-01-01.** The authoritative execution and acceptance status is now maintained in [VPS2_CURRENT_EXECUTION_PLAN.md](../01_project/VPS2_CURRENT_EXECUTION_PLAN.md). Working branch: `work/vps2-extendedplus-final-audit-20261229`; code/test baseline: `0bc3e87660fb2a17579d9faa22bfe424cae4d3da`; GitHub Actions #9594: Fast/static PASS and Integration/filesystem PASS. Subsequent checkpoint commits are documentation-only; verify the live branch ref before further work. Runtime acceptance remains NOT_RUN. The historical checkpoints below are not current branch or release-policy statements.

---

# Installer validation plan

## 1. Scope and evidence classes

This plan describes the active installer branch `feature/mtproxyl-haproxy-nginx-inspector` (PR #18, draft). Keep static checks, local regression, mocked integration, PTY interaction, disposable-VM installation, two-VPS routing and live endpoint acceptance separate. CI does not prove installation on a real VPS.

The branch-specific open work and acceptance sequence are tracked in [INSTALLER_INTEGRATION_ACCEPTANCE_BACKLOG.md](INSTALLER_INTEGRATION_ACCEPTANCE_BACKLOG.md). Existing test inventory and CI membership are in [TEST_CATALOG.md](TEST_CATALOG.md).

## 2. Profiles and stage order

The following sequences are read from the profile definitions:

| Path | Stage sequence | Optional stages | Expected result / boundary |
|---|---|---|---|
| Standard | `preflight → backup → system → remnawave → api → validate` | `api` | eGamesAPI combined Panel + local Node; the shared API token is created during the installer hand-off or configured later |
| Extended | `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque` | `api`, `proxy-stack`, `warp-masque` | One optional MTProxyL + HAProxy ingress stage; requires a prepared Xray loopback inbound |
| Extended+ | `preflight → backup → system → remnawave → api → proxy-stack → validate → routing-protection → warp-masque` | `proxy-stack`, `warp-masque` | API authorization and Routing Protection are required; Routing Protection applies Client Whitelist, Xray Server RU Guard and host-wide nftables RU Guard |
| Cascade A / Entry | `preflight → backup → system → validate` | — | Host preparation only; no Node registration, VLESS inbound or live A→B routing |
| Cascade B / Panel + Exit | `preflight → backup → system → remnawave → api → proxy-stack → validate → warp-masque` | `api`, `proxy-stack`, `warp-masque` | Panel + local Exit; live Shadowsocks bridge remains a separate operator workflow |

The combined eGamesAPI Panel + Node mode is documented by upstream as not recommended for production. The profile list is not proof of production suitability or a complete A→B cascade.

## 3. Automated checks

The CI workflow runs two jobs:

- Fast/static: `bash tests/ci-fast.sh`
- Integration/local: `bash tests/ci-integration.sh`

Run both locally from the repository root:

```bash
bash tests/ci-fast.sh
bash tests/ci-integration.sh
```

The convenience aggregate is:

```bash
bash tests/shellcheck.sh
```

The current suites include ShellCheck, Bash syntax, Python compilation, test-manifest integrity, installer profile contracts, PTY menu/orchestration, system-stage consent guards, API and Routing Protection unit/source tests, eGamesAPI adapter tests, HAProxy readiness, container/Nginx mocks, logging, external-installer TTY hand-off, backup/restore safety and bootstrap refresh.

The PTY orchestration tests are split into modules under `tests/orchestration/`. Their read loops use `select.select()` before `os.read()` so their deadlines can fire while waiting for terminal input. This makes timeout failures observable; it does not itself establish that the scenarios pass.

Use [SOURCE_MODULE_INDEX.md](../02_architecture/SOURCE_MODULE_INDEX.md) and [TEST_CATALOG.md](TEST_CATALOG.md) for exact source/test mapping.

## 4. Disposable-host integration

### Standard

On a fresh supported Debian/Ubuntu VM: run check-only first; verify consent gates; run the pinned eGamesAPI installer; verify expected containers and health; verify Nginx backup, effective config, `nginx -t`, reload and public response headers; exercise optional API-auth setup and refusal; reboot and verify persistence.

### Extended

Run the Standard baseline first. Verify network-adapter prerequisites and behavior; use a reviewed local MTProxyL installer; test HAProxy ownership, backend readiness, candidate validation and rollback; exercise each optional stage as accepted, declined and failed; test WARP/MASQUE API read-back and routing separately.

### Cascade A

Verify only Entry host preparation, backup and validation. Confirm no Panel/Node installation, inbound/outbound creation, routing mutation or firewall opening occurs.

### Cascade B

Verify Panel, database, cache, Nginx, subscription page and local Node health; Nginx hardening; no duplicate Node; API-auth setup/skip behavior; adapter and optional-stage behavior. Confirm no live A→B bridge is created automatically.

### API authentication and Routing Protection

Use a disposable Panel and disposable hosts. Verify token creation, scopes/expiry, secure storage, API failure/reconnect behavior and secret-safe logs. For Routing Protection, test whitelist provenance/rendering, Xray and nftables guard apply/read-back, existing firewall coexistence, rollback at each mutation boundary, disable/uninstall and reboot persistence. Do not test firewall lockout or rollback on a production VPS.

## 5. Backup and recovery acceptance

- Dry-run creates no directory or archive.
- Output and browse directories are independently configurable.
- Archive names are unique; old archives are not overwritten/deleted.
- Listing reports metadata and structural-validation status.
- Validation rejects traversal, out-of-scope paths, duplicate entries, unsafe links, special files and privileged bits.
- Restore requires confirmation and creates a pre-restore archive.
- Inject extraction/rename failures on disposable filesystems and document partial-restore behavior.
- PostgreSQL/Valkey volume data is not reported as restored unless separately backed up and verified.

## 6. CLI, menu and failure tests

Check invalid input, EOF, cancel, required-stage refusal, optional skip/failure, non-mutating check/dry-run, bootstrap states, unavailable HAProxy backend, Nginx rollback, unknown eGamesAPI source context, API-auth refusal and safe bridge teardown.

## 7. Stop conditions

Stop on unexpected listener ownership, failed health checks, unknown config/source context, archive validation error, partial restore, source drift, API credential leakage, unexpected firewall changes, inability to roll back, or a profile stage sequence that differs from its declared contract.

## 8. Current status

This document is a test plan, not a test result. Record PASS/FAIL/BLOCKED/SKIPPED/NOT_RUN against the exact SHA using [ACCEPTANCE_EVIDENCE_TEMPLATE.md](ACCEPTANCE_EVIDENCE_TEMPLATE.md). A workflow run must be completed for the exact target commit before CI is marked PASS. No live VPS, disposable-VM or two-VPS acceptance is implied by this documentation update.

### Latest localization verification — 2026-12-11

- Exact code HEAD `c3c568eddf56ffb8948e7e322a06d9a87d08144c`.
- Push run [#48781923755](https://github.com/brusvv/server-deployment/actions/runs/48781923755): Fast and static regressions — PASS; Integration and filesystem regressions — PASS.
- PR run [#48781928428](https://github.com/brusvv/server-deployment/actions/runs/48781928428) was still in progress at the last status check; re-check before treating PR-triggered validation as complete.
- Changes in this head unify ordinary confirmation input to `[y/N]` across locales and remove Cyrillic confirmation aliases from the shared confirmer and domain wizard. PTY tests assert the new suffix and old suffix absence.
- Full string audit, dedicated destructive-flow PTY tests and fresh disposable-VM install runs in Russian and English remain NOT_RUN.


## Latest CI result — 06.12.2026

GitHub Actions run [#1009](https://github.com/brusvv/server-deployment/actions/runs/47619116942) passed both jobs on exact SHA `d6398e7d90c44aadc89d026739ed01fb0fb48864`:

- Fast and static regressions — success (37 manifest tests / 18 required coverage items; includes the Cascade Entry preflight regression).
- Integration and filesystem regressions — success.

The preceding run #1008 failed because the new Entry preflight fixture did not export the port variables expected by the child process. The fixture was corrected in `d6398e7`; this was a test-harness issue, not a reason to weaken port validation. This confirms CI suites only. Disposable-VM installation, disposable Panel API compatibility, real nftables/Xray runtime and two-node A→B routing remain NOT_RUN.


## Latest CI result — API token lifecycle hardening — 06.12.2026

GitHub Actions run [#1024](https://github.com/brusvv/server-deployment/actions/runs/47626396988) passed both jobs on exact SHA `1b40a02c8c56e521260bbe0a9253c1e1811e84a0`.

The API-auth regressions now also cover the cleanup contract after token minting: a failed Config Profile validation or local persistence step attempts `DELETE /api/tokens/{uuid}` with the short-lived administrator JWT; if cleanup fails, the original setup error is preserved and a warning identifies the token UUID without printing the one-time token secret. Admin JWT token-management requests include `X-Remnawave-Client-Type: browser` for both local and remote HTTPS Panel URLs; forwarded-IP/proto headers remain restricted to loopback.

The code now obtains the live scope catalog with the administrator JWT and resolves only the fine-grained Config Profile list/get/update permissions. It fails closed rather than falling back to wildcard scopes, and requests a 365-day token lifetime. Automated fixtures cover scope selection, missing-catalog refusal, token rollback and secret-safe warnings.

This is mock/CI evidence only. A disposable Panel test of the actual scope catalog, successful Config Profile list/get/PATCH, denial of unrelated/destructive operations, returned expiry, token create/list/delete behavior and interrupted-process recovery remains NOT_RUN. The source change is on the current feature branch; the exact CI SHA will be recorded after the run completes.


## CI result — least-privilege Remnawave API token — 06.12.2026

GitHub Actions run [#1037](https://github.com/brusvv/server-deployment/actions/runs/47627296125) passed both jobs on exact SHA `4ffa60c43282553cfda06d1e61a341137d454ec6`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Automated tests cover scope-catalog parsing, the exact Config Profile list/get/update scopes, rejection of resource-wide read/write permissions, refusal to mint a wildcard token when scope discovery is incomplete, 365-day expiry, WARP token setup and existing rollback behavior.

The run does not exercise a live Panel. Exact scope catalog compatibility across supported Panel 3.x releases, successful list/get/PATCH with the created token, denial of unrelated/destructive operations, and actual expiry behavior remain NOT_RUN.


## Remnawave Panel version scope

The supported minimum is **Remnawave Panel 3.0.0+**. Panel 2.x is intentionally out of scope and will not be included in the test matrix. Live API-token acceptance should be performed against the Panel 3.x release actually selected by the pinned eGamesAPI install path; this does not imply support for every historical 3.x release.

The scope-catalog contract is checked against the Panel response shape: `response.wildcard`, `response.resources[]`, and each resource's `endpoints[]` entries with `key`, `method` and `path`. Automated tests reject missing or duplicate catalog data and any substitution of resource-wide permissions for the exact Config Profile endpoint scopes.


## CI evidence — Panel 3.0+ scope-catalog contract — 06.12.2026

GitHub Actions run [#1047](https://github.com/brusvv/server-deployment/actions/runs/47627742454) passed both jobs on exact SHA `bf40557e25afa85ede4451a65eea77ebfa052cb8`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Tests validate the real catalog envelope (`wildcard`, grouped `resources`, endpoint `key/method/path`), reject a missing wildcard field and duplicate Config Profiles resource groups, and reject broad resource scopes in place of exact endpoint scopes.
- Documentation now sets Remnawave Panel 3.0.0+ as the minimum supported baseline. Panel 2.x is out of scope.
- Live disposable Panel acceptance remains NOT_RUN; the CI suite uses fixtures and does not prove live Panel behavior.


## API token least-privilege status — 06.12.2026

The shared API token implementation has been tightened and documented:
- Panel baseline: Remnawave Panel 3.0.0+; Panel 2.x excluded.
- Before minting, the helper reads the administrator-only scope catalog and validates its `wildcard`, `resources` and endpoint `key/method/path` contract.
- The only current token grants are `config-profiles:list`, `config-profiles:get` and `config-profiles:update`.
- Token lifetime is 365 days.
- Missing, ambiguous or broad-only scope data fails closed; no wildcard fallback.
- Admin-JWT management calls carry `X-Remnawave-Client-Type: browser`; forwarded headers remain loopback-only.
- Post-mint validation/persistence failures trigger a DELETE rollback attempt. Cleanup warnings do not expose the one-time secret.
- Current shared-token consumer: WARP/MASQUE. Routing Protection is not yet a consumer of this shared credential.

### Latest exact CI evidence

GitHub Actions run [#1047](https://github.com/brusvv/server-deployment/actions/runs/47627742454) passed both jobs on source SHA `bf40557e25afa85ede4451a65eea77ebfa052cb8`.

The documentation follow-up, run [#1049](https://github.com/brusvv/server-deployment/actions/runs/47627806883), passed both jobs on current documentation HEAD `b9d5e6ed4aff952daff0269bddbc821400c04f78`.

CI evidence is automated/mock evidence only. The disposable Panel 3.x acceptance remains NOT_RUN, including real scope catalog compatibility, token creation and expiry read-back, Config Profile list/get/PATCH, denial of unrelated/destructive calls, live DELETE rollback and interrupted-process recovery. No disposable VM, live firewall runtime or two-node bridge acceptance is implied by these runs.

## 7. Current installer localization and terminal UX work (2026-12-11)

The Russian interface is being completed in phases. Do not equate menu translation with full localization of every installer-stage diagnostic.

Implemented in the active branch:
- Russian labels and explanations for Standard, Extended, Extended+, Cascade A and Cascade B profile selection and confirmation;
- profile confirmation now displays human-readable localized stage names instead of internal stage IDs;
- the domain wizard uses Russian role labels, HTTP → HTTPS questions, summaries, validation errors and save/backup messages;
- all ordinary confirmations in both languages display `[y/N]`; questions remain localized, only ASCII `y`/`yes` and `n`/`no` are accepted, and Enter declines;
- operator instructions for Xray loopback/PROXY protocol and stage messages for MTProxyL, HAProxy, SNI bootstrap, backup/restore and several preflight/API steps have Russian translations;
- terminal highlighting uses cyan/white for headings and input prompts, green for success, yellow for optional/warning states and red for errors; `NO_COLOR` and `TERM=dumb` disable ANSI output.

Remaining localization work:
- complete a scan of all user-visible output in `modules/00–15`, `installer/manage.sh`, helpers and error/rollback branches;
- identify any English that is an intentional upstream menu label, executable command, API endpoint, protocol field or configuration key; preserve the exact technical token and add a Russian explanation instead of translating it;
- run Russian and English PTY scenarios for every confirmation and selection flow, asserting `[y/N]`, ASCII answer acceptance, Cyrillic-answer rejection, and Enter-as-decline;
- verify colors in a PTY and verify plain output with `NO_COLOR=1` and `TERM=dumb`;
- ensure persistent logs strip ANSI escape sequences and remain readable.

Additional source/test work completed on 2026-12-11:
- localized remaining raw operator output found in the Xray network-adapter and HAProxy stages;
- added a shared cyan Readline-safe style for confirmation prompts; menu and stage-log color palettes remain centralized in their existing helpers;
- extended `installer-confirmation-ux.py` to cover localized prompt suffixes, affirmative/negative answers, input editing, color-capable terminals, `NO_COLOR=1` and `TERM=dumb`;
- existing `ci-fast.sh` and `ci-integration.sh` already include these PTY, domain-wizard, menu and log tests.

The full string audit remains open. Raw output in helpers and less frequently used error/rollback branches still needs review; do not infer full localization from the targeted module updates.

Localization verification commands:
```bash
bash tests/ci-fast.sh
bash tests/ci-integration.sh
bash tests/shellcheck.sh
python3 tests/installer-domain-wizard.py
python3 tests/installer-confirmation-ux.py
python3 tests/installer-orchestration.py
```

These tests verify source/fixture/PTY behavior only. Disposable-VM installation in both languages remains a separate acceptance gate.

## 7A. Additional bilingual CLI and destructive-flow checks (2026-12-11)

The current fast suite includes RU/EN helper checks for SNI bootstrap manager, Route Inspector, Client Whitelist, nftables Guard, Server Xray Guard, Routing Protection provider selection, domain wizard and the Remnawave migration helper.

The integration suite includes `tests/uninstall-pty.py`, which drives component removal and Server Deployment self-removal through pseudo-terminals using disposable filesystem fixtures and fake service/Docker commands. The self-removal `rm` command is intercepted by a recorder; component removal delegates only to paths proven to be within the temporary fixture root.

These checks establish mocked/unit/PTY behavior only. They do not prove the full installer on a clean disposable VM, nor every third-party/API failure message. The full user-visible string audit remains open for rare helper and rollback paths.
## 8. Current SNI loopback inbound acceptance state (2026-12-11)

The operator applied the managed Config Profile change to the dedicated test profile `StealConfig` using `lib/routing/haproxy_xray_inbound.py apply`. The command reported `Applied: ACTIVE` and created a protected backup at:

`/var/lib/server-deployment/remnawave/config-profile-backups/haproxy-xray-inbound-add-20261210T234922Z.json`

This proves the Config Profile PATCH/read-back helper reported success. It does **not** prove the inbound is enabled on the Node, included in the applicable Internal Squads, listening on loopback or carrying client traffic.

Pending manual/runtime evidence:
1. Enable `Steal-Haproxy` under the intended test Node → Core Configuration; keep `Steal` enabled.
2. Add `Steal-Haproxy` to the same Internal Squad(s) as `Steal`.
3. Verify Node is Online and `ss` shows `127.0.0.1:1443` while the existing public `:443` listener remains intact.
4. Verify 1443 is not publicly reachable and is not published by any Host/subscription.
5. Test real client traffic through the temporary HAProxy/MTProxyL bootstrap listener with PROXY protocol enabled.
6. Only after independent acceptance should final public TCP/443 cutover be planned. No production Host reassignment or public port cutover is approved by this status note.

## 9. Current CI status

The localization batch passed both CI jobs on exact code head `dc0ca6050c5baaab7760cda918743ef4e5ea6523`:
- Fast and static regressions — PASS.
- Integration and filesystem regressions — PASS.
- Evidence: [GitHub Actions run 48781068668](https://github.com/brusvv/server-deployment/actions/runs/48781068668).

The pass includes shell/static checks, test-manifest validation, configuration/unit regressions, installer PTY/orchestration tests, filesystem and logging regressions, eGamesAPI TTY hand-off checks, and Remnawave migration fixtures.

Remaining gates: complete the full user-visible string audit; add isolated destructive component/self-removal PTY tests; run clean disposable-VM installation in Russian and English. CI does not establish a live VPS/Panel/Node runtime or traffic PASS.


## 10. Verification and work plan update — 2026-12-11 19:52 MSK

### Source changes included in current code HEAD
- Shared Remnawave API setup/status output has RU/EN operator messages. This covers administrator authorization, API URL, requested scopes, token validation, granted scopes, credential storage and token-revocation warnings.
- Routing source auto-update Markdown reports now use the selected locale for headings, summaries, review-required explanations, template synchronization and safety boundaries. Commit IDs, SHA-256 values, source names, paths, counters and machine status values remain literal.
- Tests cover RU/EN helper output and generated Markdown report output.
- WARP legacy assertions run in deterministic EN locale; explicit RU assertions remain in place.
- Ordinary confirmations use `[y/N]` in both locales, accept ASCII `y/yes` and `n/no`, and treat Enter as decline. Cyrillic aliases are not accepted.

### Latest CI evidence
- Code HEAD: `39ad54fd31f4d123f2c40f2eb26f7e8cd9fa5dfd`.
- Integration and filesystem: PASS.
- Fast and static: previous attempt was cancelled. A targeted rerun of the cancelled Fast/static job was requested; its conclusion must be recorded after GitHub Actions finishes.
- Do not infer a full CI PASS from the Integration result alone.

### Remaining work and acceptance gates
1. Complete line-by-line user-visible string audit across `modules/00–15`, `installer/`, `lib/`, `checks/` and `scripts/`; prioritize direct CLI output, rollback paths and API failure handling.
2. Keep technical identifiers, config keys, commands, protocol names, API scopes and typed safety phrases unchanged; localize their operator-facing explanation.
3. Review the uninstall PTY job log and preserve evidence for component removal and self-removal in isolated fixtures.
4. Run fast/static and integration/filesystem on the same exact HEAD; both must PASS before calling the source batch CI-verified.
5. Run clean disposable-VM lifecycle acceptance in Russian and English, including install, manage, update, backup/restore and uninstall.
6. Verify terminal colors in a PTY and plain output under `NO_COLOR=1` and `TERM=dumb`; verify persisted logs are ANSI-free.
7. For SNI loopback inbound, independently verify Node heartbeat, absence of external reachability/public Host exposure for 1443, and real temporary HAProxy/MTProxyL traffic with PROXY protocol.
8. Keep existing public Host and `:443` unchanged until the above runtime checks pass and a separate cutover is explicitly approved.

### Runtime facts that are confirmed vs not confirmed
Confirmed by operator evidence: managed Config Profile apply reported ACTIVE; the operator enabled the inbound on the intended Node and Internal Squad(s); the supplied `ss` output showed `127.0.0.1:1443` and existing `*:443` listeners under the same Xray process.
Not independently confirmed: Panel Node heartbeat, Squad membership via API read-back, external inaccessibility of 1443, absence from Host/subscription, and end-to-end client traffic. No public cutover has occurred.


## Verification update — 2026-12-12

### Exact CI checkpoint

- PR #18 starting HEAD: `3fb407dfbe63953de957ff4022c79c3d0181892b`.
- Run [#48897923994](https://github.com/brusvv/server-deployment/actions/runs/48897923994): Integration/filesystem — PASS; Fast/static — CANCELLED during its suite step, so overall CI is not green.
- Run [#48897923966](https://github.com/brusvv/server-deployment/actions/runs/48897923966): Remnawave user migration fixtures — PASS.
- The Integration log explicitly confirms the uninstall PTY suite passed, along with RU/EN install CLI PTY, MTProxyL runtime inspector, WEB read-only preflight and offline renderer regressions.

### Localization progress

- EN/RU installer dictionaries: 223 keys each, no missing keys or duplicates.
- Localized the remaining direct operator-owned output in the MTProxyL runtime inspector and offline WEB renderer; expanded RU assertions for both normal and blocked/error paths.
- Technical identifiers, API fields, ports, paths, hashes and raw third-party diagnostics are intentionally preserved.
- Full source audit across `modules/00–15`, `installer/`, `lib/`, `checks/` and `scripts/` remains open; rare rollback and external-command failure branches still need review.

### Remaining work and gates

1. Run Fast/static and Integration/filesystem on the same final PR HEAD; both must PASS.
2. Finish the exhaustive source-level localization scan and add focused RU/EN assertions for remaining direct CLI/helper paths.
3. Repeat uninstall PTY safety checks on a clean disposable VM.
4. Perform clean disposable-VM install/manage/update/backup/restore/uninstall in Russian and English.
5. For SNI, independently verify Node heartbeat, Squad read-back, :1443 external inaccessibility, Host/subscription exposure and real traffic through HAProxy/MTProxyL + PROXY.
6. Do not change the public Host or TCP/443 until those checks pass and a separate cutover is approved.

### Confirmed runtime facts

The operator-provided socket output showed `127.0.0.1:1443` and `*:443` listening under the same Xray process. The operator also confirmed `Steal-Haproxy` is in the same Internal Squads as `Steal`. Node heartbeat, external isolation, subscription/Host exposure and real client traffic are not independently verified.


## Follow-up verification plan — 2026-12-12

- Domain Route Inspector: verify both quick and full Russian terminal reports, including route explanations, DNS context, missing-context warnings, inbound/source labels and blocked Core diagnostics. Keep JSON values and status identifiers unchanged.
- SNI bootstrap manager: verify `ru_RU` regional locale, safe localized handling of configuration/status errors and unchanged English help.
- CI workflow: verify the new concurrency policy does not cancel the active PR run when a newer commit is queued. A PASS still requires both jobs on the same exact HEAD.
- The exhaustive user-visible string audit remains open for rare rollback/helper branches and raw third-party diagnostics. Preserve raw upstream error detail where it is useful, but provide a localized operator-facing context.


## Additional MTProxyL diagnostic localization — 2026-12-12

- Added RU/EN output and help checks for the MTProxyL WEB + Selfmask readiness inspector and the pinned WEB preflight, including a blocker test for the native shared-WEB `PROXY_PORT=443` prerequisite.
- Regional locale values such as `ru_RU` are now covered by the focused tests.
- These are mocked read-only checks. They do not enable WEB, change Telemt settings, reload HAProxy or alter public listeners.
- Continue the exhaustive string audit for the remaining direct diagnostics and rare helper/rollback paths. Full localization is not yet accepted.


### MTProxyL report-detail assertions — 2026-12-12

- The WEB preflight regression now checks localized Telemt handover state, TCP socket count, Xray listener preservation, private listener reservation and the staged `PROXY_PORT` blocker. Technical identifiers and runtime values remain unchanged.
- This is read-only mocked acceptance. It does not execute WEB enable, mutate Telemt settings, reload HAProxy or change listeners.


### HAProxy helper localization — 2026-12-12

- Added Fast/static RU/EN/ru_RU tests for both the managed HAProxy candidate generator and SNI bootstrap candidate helper. Tests use temporary configs/paths only; they do not call systemd, mutate active config or reload HAProxy.
- Retain the existing disposable-VM gate for real stage acceptance and rollback. Source-level localization and fixture tests are not runtime acceptance.


### HAProxy helper and uninstall prompt regressions — 2026-12-12

- Added fast RU/EN/ru_RU CLI checks for the HAProxy candidate generator and SNI bootstrap config helper, using temporary source/target paths only.
- Tightened uninstall PTY assertions so the destructive component-removal prompt and cancellation text must match the selected language. Existing fake-command and temporary-path safety boundaries remain in place.
- These checks do not replace clean disposable-VM install or uninstall acceptance.


### HAProxy helper fallback errors — 2026-12-12

- Added RU/EN fallback diagnostics for otherwise-unmapped OS/filesystem/encoding exceptions from the HAProxy config and SNI bootstrap helper CLIs. Raw cause text is preserved after a localized operator explanation.
- Fast/static regression now covers these generic exception paths using temporary missing/corrupt fixture files. No active config, service or firewall is modified.

## Verification update — 2026-12-12 (PR #18 HEAD 2f44182)

### CI

- Current exact HEAD: `2f44182a40664fa345241fc6cb8f697327cc4c09`.
- PR #18 is still open, Draft and mergeable.
- Shell checks PR run [#48964364606](https://github.com/brusvv/server-deployment/actions/runs/48964364606): Fast/static and Integration/filesystem are running; final PASS is not yet established.
- Remnawave user migration fixtures [#48964364556](https://github.com/brusvv/server-deployment/actions/runs/48964364556): PASS.
- An earlier Fast/static run failed because the MTProxyL readiness checker referenced an undefined `_localized_label()`; the missing helper has been added without changing the existing validation logic. The exact current HEAD must still pass both principal jobs.

### Source and tests in this update

- Fixed RU label rendering in the MTProxyL readiness checker, including dynamic syntax labels, SNI membership, duplicate domains and loopback bind details.
- Normalized Russian locale handling in the cascade and Remnawave container audit helpers, and translated the remaining route-section label.
- Added localized operator context to unexpected MTProxyL WEB preflight and offline-renderer errors while retaining the original external diagnostic.
- Localized the runtime-inspector error for missing/non-regular `settings.conf`.
- Added targeted regression coverage for those paths and for `ru_RU`.
- The English/Russian installer dictionaries still have 223 unique keys each, with no missing keys or duplicates.

### Remaining acceptance

1. Confirm both primary CI jobs pass on the same exact current HEAD.
2. Finish the exhaustive string and exception-path audit across modules, installer, libraries and helper scripts.
3. Re-run destructive PTY tests on a disposable VM and complete RU/EN fresh-VM lifecycle acceptance.
4. Verify Node heartbeat, Squad membership by read-back, external isolation of :1443, and real temporary HAProxy/MTProxyL client traffic using PROXY protocol.
5. Keep public Host and :443 unchanged until those checks pass and a separate cutover is approved.

No VPS, Panel, firewall, service or public-port changes were made.

## Verification update — 2026-12-12 (regional locale and HAProxy confirmation)

### Current source and CI

- Source checkpoint: `1855ce5ca44fe9a1f1fd0416edd8d0c7cfa62ef9`.
- PR #18 remains open, Draft and mergeable.
- Shell checks PR run [#48966820471](https://github.com/brusvv/server-deployment/actions/runs/48966820471) is queued; Fast/static and Integration/filesystem are not yet PASS on this checkpoint.
- Remnawave migration fixtures [#48966820398](https://github.com/brusvv/server-deployment/actions/runs/48966820398) passed on this exact checkpoint.
- Earlier Integration attempts explicitly passed the destructive uninstall PTY suite but stopped later on test-fixture defects. The current branch contains corrections for regional prompt expectations and management-menu PTY newline handling; revalidation is pending.

### Changes in this update

- Normalized Russian locale handling across installer bootstrap and saved-language paths, menu loading, modules, shared shell messages, Remnawave helpers, routing/protection CLI helpers, Xray inbound management, cascade/container/MTProxyL diagnostics and pinned MTProxyL wrapper.
- eGamesAPI receives only its supported `ru` language key even when Server Deployment is launched with a regional value such as `ru_RU`.
- HAProxy confirmation now displays `[y/N]` in every language and accepts only ASCII `y/yes`. Added isolated PTY regression coverage for acceptance/decline and Cyrillic-answer rejection.
- Added/extended regional-locale tests in installation bootstrap, domain wizard, management menu, Remnawave/eGamesAPI helpers, Xray inbound, MTProxyL wrapper and uninstall paths.
- The test manifest and Integration runner include the new HAProxy confirmation PTY test. Shell-only and PTY tests do not replace a disposable-VM install or live runtime acceptance.

### Remaining gates

1. Confirm Fast/static and Integration/filesystem both pass on the same exact current HEAD.
2. Finish rare exception/rollback string audit and inspect the resulting logs for ANSI-free persistence.
3. Complete RU/EN fresh disposable-VM lifecycle acceptance.
4. Verify Node heartbeat, Squad membership by read-back, :1443 external isolation and Host/subscription exposure.
5. Exercise temporary HAProxy/MTProxyL PROXY sender/receiver agreement and real client traffic only on the approved test path.
6. Keep public Host and :443 unchanged until those checks pass and a separate cutover is authorized.

No production VPS, Remnawave profile/Host, firewall, service or public port was changed.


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

## Revalidated CI and runtime gate checkpoint — 2026-12-21

Integration #18 exact HEAD: 510acd4f2abc9fc1146676d60a62599d6e1f3bf2. Push and PR events both pass Fast/static and Integration/filesystem regressions; Remnawave migration fixtures pass. AUD-15 source cleanup and foreign-ownership regressions are verified on this exact SHA. Real HAProxy parse/reload and toggle lifecycle remain a separate runtime gate.

Current related heads: #35 9e5e9f7d31411ec26261ad8ac4ae1504478fceb4 (open, mergeable=true / clean, push + PR shell PASS); #36 b52710deb47b32c0f5519d169688d54691d5716b (open, push/PR shell + candidate checks pass); #39 36274d560d04f95c98cd6dc6e85aff9207d6f21e (open, push/PR shell + candidate checks pass); #40 64e8c4c96cca9e0a33fb95aab5d710f9126365ef (open, Source Intelligence and Fast/static pass; Integration/filesystem PASS on push and PR). #32 and #41 are closed/merged as observed from GitHub.

Operational gates remain separate:
1. Disposable Ubuntu 24.04 Ownership VM-01…VM-08, trusted launcher, snapshot, independent before/after evidence and recovery/rollback — NOT RUN.
2. HAProxy runtime parse/reload and HTTP redirect toggle including foreign ACL/backend preservation — PENDING.
3. Nginx effective include-context with nginx -T in a disposable fixture — PENDING.
4. Disposable live Panel: API token creation, WARP PATCH/read-back/recovery and Node rollout/heartbeat — PENDING.
5. Full Backup/Restore: database, Docker volumes, certificate/application state, interrupted restore and rollback — NOT IMPLEMENTED/NOT ACCEPTED; Restore Apply stays DISABLED.

The only accepted evidence at this checkpoint is source/static/mock/filesystem CI. No production service, firewall, :443 listener, Host/Profile, subscription, client config, VPS or VM was mutated. XRAY_SEND_PROXY=0 remains required.
