# Audit installation paths — 2026-12-09

## Scope and evidence boundary

**Reviewed branch:** `feature/installer-menu-routing-protection`  
**Reviewed HEAD:** `e370e611d724ccbaf8cd2285155615682f4ca7cc`  
**Repository:** [brusvv/server-deployment](https://github.com/brusvv/server-deployment/tree/feature/installer-menu-routing-protection)

This is a source and test-harness audit of the installer entrypoints, profile declarations, stage dispatcher, relevant modules, and current CI evidence. No source code was changed during this audit. No production or disposable VPS was modified.

Evidence levels are kept separate:

1. Source-level behavior and control-flow conclusions.
2. Local fixture, mocked integration and PTY test coverage.
3. Exact-SHA GitHub Actions result.
4. Disposable-VM, live Panel, live firewall and two-node acceptance.

A successful lower level is not treated as proof of a higher level.

## Executive summary

- The branch has five interactive profiles: Standard, Extended, Extended+, Cascade A / Entry, and Cascade B / Panel + Exit.
- Both CI jobs passed on the exact reviewed SHA: [Actions run #2272](https://github.com/brusvv/server-deployment/actions/runs/48263523259).
- The fast suite explicitly reported `nftables isolated-kernel preflight: SKIPPED`; the CI runner did not prove the real network-namespace kernel path.
- No clean-VM profile installation, live Remnawave Panel token lifecycle, public endpoint, MTProxyL cutover, reboot persistence, or A→B client traffic was run.
- Three source-level installation-path defects remain important: the MTProxyL optional stage can abort on the expected occupied 443 port; the upstream-supported Caddy choice is incompatible with the mandatory Nginx-only post-install audit; and the direct full `--run` path does not set Extended+ profile context before creating API credentials.
- AUD-01's false-success reporting is fixed. AUD-02 is partially fixed by the strict read-only profile gate; a separate read-only Config Profile inspector now checks stored loopback/PROXY-protocol settings, while live Node listener verification remains manual.

## 1. Interactive profile matrix

The stage sequences below are read from the profile files in this branch.

| Profile | Stage order | Optional stages | Actual boundary |
|---|---|---|---|
| Standard | `preflight → backup → system → remnawave → api → validate` | `api` | eGamesAPI combined Panel + local Node |
| Extended | `preflight → backup → system → remnawave → api → adapter → mtproxyl → haproxy → validate → warp-masque` | `api`, `mtproxyl`, `haproxy`, `warp-masque` | Single-host Panel + Node; network adapter is guidance; proxy integrations are optional |
| Extended+ | `preflight → backup → system → remnawave → api → adapter → mtproxyl → haproxy → validate → routing-protection → warp-masque` | `backup`, `mtproxyl`, `haproxy`, `warp-masque` | Foreign single host; API and Routing & Protection are mandatory |
| Cascade A / Entry | `preflight → backup → system → validate` | — | Host preparation only; no Entry Node registration or A→B route |
| Cascade B / Panel + Exit | `preflight → backup → system → remnawave → api → adapter → mtproxyl → haproxy → validate → warp-masque` | `api`, `mtproxyl`, `haproxy`, `warp-masque` | Panel + local Exit; bridge is still a separate operator workflow |

### Profile-specific conclusions

- **Standard:** API setup may be skipped; this does not configure Client Whitelist, Xray Server Guard or nftables Guard.
- **Extended:** API, MTProxyL, HAProxy and WARP/MASQUE can be skipped. The adapter stage itself does not modify a Config Profile.
- **Extended+:** the shared API stage provisions separate least-privilege tokens for Config Profiles, Subscription Templates and Host Inspector; Routing & Protection then applies Client Whitelist, Xray Server RU Guard and nftables RU Guard. The Xray Config Profile update still requires a local Node redeploy/restart and runtime verification, which the stage prints as a next action.
- **Cascade A:** correctly remains preparation-only.
- **Cascade B:** does not create the live A→B bridge automatically.
- The combined eGamesAPI Panel + local Node installation is still documented as not recommended by upstream for production.

## 2. Installer entrypoints and paths

### Bootstrap

`install.sh` defaults to `main`. The Extended+ integration branch must be requested explicitly (for example with `SD_GIT_REF=feature/installer-menu-routing-protection`). Existing checkouts on another branch, dirty checkouts and diverged checkouts are rejected rather than silently overwritten. The bootstrap uses a sparse checkout that omits Markdown/docs from the deployment working tree.

**Assessment:** the branch-selection and dirty-checkout guards are good safety controls. A user who forgets to request the feature branch will get `main`, not this integration candidate; this is documented in README.

### No-argument launch

- Interactive TTY: opens the language/profile menu.
- Non-interactive: falls through to the default `MODE=check` path.

The menu collects the profile and explicit confirmation before stage execution. It handles the menu language and management menu separately from installation stages.

### `--check`

Runs the complete 11-stage diagnostic route in check mode, collecting non-zero stage exits and continuing through the remaining stages. The stage implementations inspected contain explicit check-only branches for package preparation, eGamesAPI, MTProxyL, HAProxy, backup, WARP/API and Routing Protection.

**Important interpretation:** `--check` is a read-only inventory/preflight, not a strict readiness or live-acceptance gate. Some domain, port and service checks intentionally emit warnings and return success; Routing Protection status can report `BLOCKED` subcomponents while the status command itself exits successfully. Review the rendered per-component state, not only the process exit code.

### Direct full `--run`

The direct `install.sh --run` path is coded as a complete Extended+ route, but it does not set `SD_INSTALL_PROFILE=remnawave-extended-plus`. This creates a mismatch with the profile-aware API stage:

- `modules/11-remnawave-api.sh` calls `configure-extended-plus` only when `SD_INSTALL_PROFILE` is exactly `remnawave-extended-plus`.
- Without that variable it calls `initial`, which creates only the ordinary Config Profile token.
- The later Routing & Protection stage requires the dedicated Client Whitelist token and stops if it is missing.

Therefore a fresh direct `--run` can reach Routing & Protection without the token that this route requires. It may work only if the separate Client Whitelist token already exists from an earlier setup. The current `tests/install-run-policy.py` uses fake stage modules and verifies order/exit policy; it does not exercise the real API-stage/token contract.

The same direct full-run path also opens the Shadowsocks bridge configuration wizard before stages when a TTY is present, even though the route is described in code as Extended+ Foreign Single. That wizard only edits local `config/ports.env`; it does not create a live bridge. This is an unnecessary and potentially confusing prompt on the single-host path.

### `--run --stage NAME`

Runs one module directly. This is useful for controlled retries, but it bypasses the profile's dependency graph and stage ordering. Operators must verify prerequisites and profile context themselves; this path is not equivalent to a full profile run.

### `--configure-bridge`

Persists bridge desired settings in local `config/ports.env` with a file backup. The wizard explicitly says it does not create/remove live bridge components. Live bridge setup and teardown remain separate eGamesAPI operations.

## 3. Confirmed findings

### INST-AUD-20 — MTProxyL optional stage can abort a fresh Extended-family profile

**Priority:** P1  
**Status:** OPEN — confirmed by source control flow and documented host topology  
**Affected profiles:** Extended, Extended+, Cascade B; also the direct full `--run` route

The eGamesAPI combined Panel + Node deployment uses host networking for the Node/Xray runtime and the project README/runtime model documents `rw-core` as owning host TCP/443. The MTProxyL stage calls `assert_public_ports_free` for TCP/80 and TCP/443 before it asks the operator whether to continue.

If MTProxyL is not already installed and TCP/443 is occupied by the expected eGamesAPI/Xray listener:

1. `assert_public_ports_free` calls `die` and exits non-zero.
2. The operator is not offered the stage's normal decline/skip prompt because the port check happens first.
3. The parent treats only exit 10 (skip) and exit 11 (optional failure) as optional outcomes. A generic exit 1 stops the profile.
4. The adapter stage before MTProxyL prints manual loopback/PROXY-protocol instructions but does not modify the Config Profile or pause for a coordinated cutover.

Thus an optional component can stop the whole Extended-family profile on the expected initial topology. The safe behavior should be an explicit `SKIPPED` outcome when prerequisites are not ready, or a separately designed and verified cutover checkpoint before the MTProxyL installer is offered. Do not weaken the public-port guard itself.

**Regression needed:** run the actual MTProxyL stage through the profile dispatcher with a fake `ss` reporting 443 occupied. Verify the operator receives a clear skip path, the profile continues, and no listener is stopped or reconfigured. Separately test the ready-for-cutover path with 80/443 free and a real disposable VM.

Source: [MTProxyL stage](../../modules/04-mtproxyl.sh), [Extended profile](../../profiles/remnawave-extended/profile.sh), [Extended+ profile](../../profiles/remnawave-extended-plus/profile.sh), [Cascade B profile](../../profiles/remnawave-cascade/exit-panel.sh), [profile dispatcher](../../installer/main.sh).

### INST-AUD-21 — eGamesAPI Caddy selection is incompatible with mandatory Nginx post-install checks

**Priority:** P1  
**Status:** OPEN — confirmed against the current upstream main commit resolved by the installer  
**Affected profiles:** Standard, Extended, Extended+, Cascade B

The current eGamesAPI upstream `main` resolves to commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` (version 3.8.4). Its interactive installer offers both Nginx and Caddy for the combined Panel + Node setup. The Caddy path creates `remnawave-caddy` and `/opt/remnawave/Caddyfile`, not `remnawave-nginx` and `/opt/remnawave/nginx.conf`.

After the upstream installer returns, this branch unconditionally runs:

- `checks/remnawave-container-audit.sh`, which requires `remnawave-nginx`;
- `checks/remnawave-nginx-hardening.sh --apply`, which requires `/opt/remnawave/nginx.conf`, a running `remnawave-nginx` container and the Nginx CLI.

A user can therefore complete the upstream Caddy installation and then have this project report the Remnawave stage as failed. The local wrapper must either constrain the upstream choice to the supported Nginx path before execution, or implement backend-aware container and hardening checks for Caddy. It must not discover incompatibility only after the external installer has already deployed the stack.

Evidence: [upstream installer at resolved commit](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/install_remnawave.sh), [local container audit](../../checks/remnawave-container-audit.sh), [local Nginx hardening](../../checks/remnawave-nginx-hardening.sh), [eGamesAPI stage](../../modules/02-remnawave.sh).

### INST-AUD-22 — Direct full `--run` omits Extended+ API profile context

**Priority:** P1  
**Status:** OPEN — confirmed by source sequence  
**Affected path:** `sudo ./install.sh --run` on a fresh host

The direct full-run dispatcher unconditionally includes the required API and Routing Protection stages, but does not export `SD_INSTALL_PROFILE=remnawave-extended-plus`. The API stage therefore takes the generic `initial` path instead of `configure-extended-plus`. The generic setup creates the Config Profile token, while Routing Protection also requires the dedicated Client Whitelist token.

Fix the context explicitly in the direct full-run route, or remove/replace that route with a deliberate profile selection. Add a behavioral test using the real API-stage script and a fake Panel adapter/state store; do not rely only on a fake module that records stage names.

The direct route should also not invoke the Shadowsocks bridge wizard unless the operator explicitly selected a cascade/bridge workflow.

Evidence: [direct dispatcher](../../install.sh), [API stage](../../modules/11-remnawave-api.sh), [API CLI](../../lib/remnawave_api.py), [direct-run policy test](../../tests/install-run-policy.py).

### Existing AUD-01 — Network adapter is a manual hand-off, not a completed configuration stage

**Priority:** P1  
**Status:** STILL OPEN in this branch

`modules/03-network-adapter.sh` reads local settings and prints the intended Xray loopback/PROXY-protocol configuration. It explicitly says no Remnawave Config Profile was changed. However, the profile dispatcher reports a zero exit as stage success and the stage is required in Extended, Extended+ and Cascade B.

The stage summary can therefore imply that the adapter was configured when the code only printed instructions. Rename/classify it as a guided manual hand-off, or add an explicit acknowledgement and a read-back proving the selected Config Profile actually has the intended inbound. Do not claim configuration success from a successful informational script.

### Existing AUD-02 — Final service validation remains warning-only

**Priority:** P1  
**Status:** STILL OPEN in this branch

`modules/06-validation.sh` invokes domain, port and service checks and then prints `Validation completed`. `checks/services.sh` warns when Xray/HAProxy is missing or inactive but does not fail. Domain resolution and public port occupancy are also warnings in their current checks.

This is useful diagnostic behavior, but it is not strict profile acceptance. Define a separate profile-aware strict acceptance command that knows which services are required at each lifecycle point. Keep the diagnostic validation command non-destructive and distinguish WARN/NOT_READY from PASS.

## 4. Documentation drift found

The following documents do not currently describe the reviewed branch consistently:

| Document | Drift |
|---|---|
| `docs/02_architecture/INSTALLER_ARCHITECTURE.md` | Still calls Extended+ “проектируется” and says it must not yet be available in the menu, although the profile and menu entry are implemented. |
| `docs/05_quality/INSTALLER_VALIDATION_PLAN.md` | Header identifies `feature/remnawave-api-auth-and-fresh-install`, omits Extended+ from the profile matrix and contains historical CI/token statements that predate the current Extended+ multi-token flow. |
| `docs/05_quality/INSTALLER_INTEGRATION_ACCEPTANCE_BACKLOG.md` | Active target and CI baseline are old; its API permission-gap statement says Client Whitelist uses the Config Profile token, whereas current Extended+ setup creates a separate Subscription Template token. |
| `docs/03_workstreams/remnawave/INSTALLATION_PROFILES.md` | Extended+ sequence places `routing-protection` before `validate`; the executable profile places `validate` before `routing-protection`. |
| `docs/05_quality/INSTALLER_AUDIT_FINDINGS.md` | Its header and several historical conclusions target an older branch; current findings should be appended with exact branch/SHA rather than silently treating the old audit as current. |

Update these documents from the source of truth in the profile files and current token implementation. Preserve historical evidence with its original SHA; do not rewrite old CI PASS records as current results.

## 5. Test coverage and what CI actually proves

The current CI run [#2272](https://github.com/brusvv/server-deployment/actions/runs/48263523259) passed both jobs on exact SHA `e370e611d724ccbaf8cd2285155615682f4ca7cc`:

- Fast and static regressions — PASS.
- Integration and filesystem regressions — PASS.
- Isolated nftables kernel namespace preflight — SKIPPED on the GitHub runner.

Coverage is valuable but layered:

- `tests/installer-profiles.sh` verifies declared stage lists.
- `tests/orchestration/profiles.py` runs the real menu/dispatcher in a PTY but replaces stage modules with fakes; it tests stage order and optional/required exit handling.
- `tests/install-run-policy.py` replaces all stage modules with fakes; it tests the direct full-run stage order and mandatory/optional exit policy.
- `tests/install-check-only.py` replaces all stage modules with fakes; it tests traversal, continuation after a failed read-only stage and absence of fixture state/backup directories.
- Individual module/component suites cover many local contracts and mocked failures.

These tests do not execute a full real profile with the actual modules against a disposable Panel/host. In particular, the direct-run API-token mismatch and MTProxyL occupied-port/optional-stage interaction are outside the current fake-module assertions.

## 6. Required acceptance matrix — NOT RUN

Run only on disposable supported Debian/Ubuntu VMs with a provider console and independent snapshot:

1. Standard fresh install; API setup accepted and declined; reboot; repeat run.
2. Extended fresh install with MTProxyL/HAProxy/WARP each declined, ready and failure-injected. Include the expected occupied TCP/443 state after eGamesAPI.
3. Extended+ fresh install with required API tokens, three Routing Protection components, partial apply/recovery, Node redeploy, actual client egress and reboot persistence.
4. Cascade A preparation-only; prove no Node, inbound or route is created.
5. Cascade B Panel + Exit; prove no A→B bridge is silently created.
6. Direct `--run` and direct `--check` entrypoints, including no-TTY behavior and correct profile context.
7. Nginx and Caddy upstream choices, or explicitly constrain the supported choice before installation.
8. Re-run/upgrade, interrupted install recovery, backup/restore and uninstall/reinstall.

For each run record exact SHA, VM image/version, snapshot ID, selected profile, answers to optional prompts, stage log, container IDs/digests, listeners, firewall rules, API state (redacted), service health and reboot result.

## 7. Recommended correction order

1. **P1 — MTProxyL optional-stage contract:** preserve the public-port guard, but return an explicit safe skip before prompting when the required cutover is not ready; add dispatcher-level regression. Design a separate coordinated cutover checkpoint for actual installation.
2. **P1 — eGamesAPI backend contract:** support Caddy end-to-end or reject that choice before the upstream installer starts.
3. **P1 — direct `--run` context:** set Extended+ context or replace the legacy route with explicit profile selection; test real API-stage behavior.
4. **P1 — truthful stage reporting:** mark the adapter as manual/not configured and distinguish diagnostic warnings from strict acceptance.
5. **P1 — documentation sync:** reconcile architecture, profile matrix, API token model and current branch/SHA.
6. **P0 acceptance gate:** complete the disposable-VM profile matrix before treating this branch as production-ready.

**Disposition:** source audit and CI evidence recorded. No source changes, branch merges, branch deletions, live Panel changes, firewall changes or VPS operations were performed.

## 8. Follow-up remediation status — 2026-12-09

The audit above is the original source snapshot at `e370e611d724ccbaf8cd2285155615682f4ca7cc`. The following remediation commits were applied afterward on `feature/installer-menu-routing-protection`; the original findings and historical evidence are retained above rather than rewritten.

| Finding | Status | Implementation and evidence |
|---|---|---|
| INST-AUD-20 — MTProxyL occupied public port aborts optional profile | **FIXED in source/tests** | `modules/04-mtproxyl.sh` now reports `SKIPPED` and returns 10 when TCP/80 or TCP/443 is occupied. It does not fetch or execute the upstream installer and does not stop existing listeners. Regression updates in `tests/mtproxyl-installer-guard.sh` verify both ports and no installer execution. Commits: `6352f97957d0d0341cb8149189a1e3ac14b5b848`, `4e6274c60c5123600dbd8bd9c62a4a587cd63735`. CI [#2280](https://github.com/brusvv/server-deployment/actions/runs/48265721990) passed both jobs. The actual module and generic dispatcher optional-exit contract are tested separately; a real full-profile VM run remains outstanding. |
| INST-AUD-22 — direct full `--run` omits Extended+ context | **FIXED in source/tests** | Direct full `--run` now exports `SD_INSTALL_PROFILE=remnawave-extended-plus` before the API stage. The implicit interactive Shadowsocks bridge wizard was removed from this route; bridge settings remain available through explicit `--configure-bridge`. `tests/install-run-policy.py` asserts the profile context is set before the API stage and the bridge wizard is not auto-invoked. Commits: `ff708c00a73ab34bad73f9cdbee7f49c13d3459f`, `9d7bfce3374fa51f245a54690f07b4f9aa36c4c8`. CI [#2282](https://github.com/brusvv/server-deployment/actions/runs/48266009703) passed both jobs. |
| INST-AUD-21 — eGamesAPI Caddy choice conflicts with Nginx-only checks | **FIXED in source/tests** | `lib/egamesapi-prefill.py` now applies a strict, single-anchor compatibility patch to the fetched upstream installer: `show_webserver_select()` selects Nginx automatically and does not offer Caddy. If upstream changes the expected menu function, patching fails closed before the third-party installer is executed. `modules/02-remnawave.sh` discloses this constraint before confirmation. Regression coverage is in `tests/egamesapi-prefill.py` and the PTY fixture `tests/egamesapi-tty-handoff.py`. Commits: `3e150c67ee4623666f292419e768f023e80ee569`, `69361d2f47d90efd9daec3e92383cbe41ae9a666`, `3d7ca6912188d0fc7719053e470846a3143a088f`, `ab2acecb5abad013f59dd100b079e10179d4ba30`. CI [#2286](https://github.com/brusvv/server-deployment/actions/runs/48266419533) passed both jobs. Caddy is intentionally unsupported by this wrapper; backend-aware Caddy audit/hardening has not been implemented. |

### INST-AUD-01 — Network Adapter stage reports manual guidance as success

**Status: FIXED in source/tests**

`modules/03-network-adapter.sh` returns reserved status 12 in run mode because live Node runtime verification remains manual; check mode remains read-only and returns 0 with an explicit MANUAL hand-off notice. When the Config Profile API token exists, run mode offers a numbered GET-only inspection of the selected profile's stored loopback inbound and PROXY-protocol settings. The stage never PATCHes the Panel. The profile dispatcher records a manual stage, continues, and includes it in the final incomplete-deployment summary. The direct full-run path has equivalent handling.

Regression coverage: `tests/network-adapter-manual.sh`, PTY profile orchestration, and direct-run policy. Commits include `a0793b5ded36b8f159b0ac020ad9ae5c312c86eb`, `4ea5d5dfd9b75e7031ddfb3a39a149180f2646e8`, `304cf9efe3b262dbad13df9b9247b2aba6089ad3`, `61d724de8049ef0fd2af969e02ef7400ed43c42f`, `6b405e6bd291d2ca45947e6390f5d8c8c368c2d5`, and `1ade90bc3f7e7b8cab4715f33b027499fb6d9b38`. CI [#2307](https://github.com/brusvv/server-deployment/actions/runs/48267705665) passed both jobs. This is truthful manual-state reporting, not automated profile mutation.

### AUD-02 — warning-only diagnostic validation versus strict profile acceptance

**Status: PARTIALLY FIXED — strict profile gate and read-only Config Profile inspection added**

Added `checks/profile-acceptance.sh --profile <profile-id>` backed by `checks/profile_acceptance.py`. The command has an explicit profile policy, emits machine-readable JSON, and returns exit 0 only when all checks implemented for that profile pass; otherwise it returns exit 2. The existing `modules/06-validation.sh` remains diagnostic and warning-oriented.

Profile policies:
- Standard: required eGamesAPI containers and health checks plus Panel, subscription and Node domain resolution. API remains optional.
- Extended and Cascade Exit: same runtime checks plus `MANUAL_REQUIRED` for the live Config Profile/Node adapter hand-off. The installer can inspect the stored profile by numbered selection through GET `/api/config-profiles/{uuid}`, but this does not prove the Node loaded it or that Xray is listening.
- Extended+: same runtime hand-off gate plus RU-zone, DLC checkout, generated artifact, API credentials, nftables ownership and applied journal checks.
- Cascade Entry: only its host-preparation toolchain is checked; no Panel/Node runtime is expected.

Regression coverage: `tests/profile-acceptance.py`; registered in `tests/test-manifest.json` and fast CI. User documentation: `docs/05_quality/PROFILE_ACCEPTANCE.md`.

**Important boundary:** this is a strict gate for the local automated evidence currently available, not a production certification. It does not prove client traffic, remote Panel writes/read-back, reboot persistence or IPv4 packet behavior. In particular, the adapter inspector validates only the stored Config Profile's `config.inbounds`: exactly one inbound on the configured loopback port, the expected loopback `listen`, and `streamSettings.sockopt.acceptProxyProtocol=true`. It never writes to the Panel. The live Node listener/profile reload and end-to-end traffic remain unverified. Extended+ protection checks verify local prerequisites and journal state, not every live client template. Disposable-VM acceptance remains required. CI [#2316](https://github.com/brusvv/server-deployment/actions/runs/48274569631) passed both Fast/static and Integration/filesystem jobs after correcting the test-manifest evidence label.

### Current verification boundary

- Latest code HEAD for read-only Config Profile inspection: `613af2f64d27f794a8d5e756dcc6e405df31c8d9`.
- CI [#2351](https://github.com/brusvv/server-deployment/actions/runs/48276499550): Fast/static and Integration/filesystem regressions — PASS, including the Node-association output regression after correcting its fixture. Earlier CI [#2341](https://github.com/brusvv/server-deployment/actions/runs/48276000207) also passed both jobs before the Node summary was added. Earlier CI [#2286](https://github.com/brusvv/server-deployment/actions/runs/48266419533) and [#2307](https://github.com/brusvv/server-deployment/actions/runs/48267705665) also passed both jobs.
- The previous MTProxyL and direct-run fixes also passed their own exact-SHA CI runs (#2280 and #2282).
- No production VPS, live Panel, host firewall, public listener, or disposable VM was changed or tested by these source commits.
- Still open: finish documentation drift listed in section 4; add independent live Node listener/profile-reload verification to the Network Adapter hand-off; extend Extended+ acceptance to verify live template read-back and packet behavior; complete the disposable-VM acceptance matrix and real integrated MTProxyL optional-skip proof.

**Updated disposition:** the three P1 installation-path blockers and AUD-01 manual-stage reporting finding now have source fixes and regression coverage. This does not establish production readiness; complete the remaining truthful-status/documentation work and disposable-VM acceptance before deploying this branch.
