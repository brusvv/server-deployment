# Clean VPS installation acceptance — handoff

Historical operator-baseline date: 2026-12-14 (stale; not current pre-change evidence)
Repository: `brusvv/server-deployment`
Working branch: `feature/mtproxyl-haproxy-nginx-inspector`
Operator checkout observed HEAD: `5d86e1f` (`docs: define HAProxy to Xray PROXY CI evidence boundary`)
Related plan: [MTProxyL / HAProxy / Nginx Inspector audit plan](./FEATURE_MTPROXYL_HAPROXY_NGINX_INSPECTOR_AUDIT_PLAN.md)

## Purpose

Track the live, clean-VPS acceptance from its actual starting point. This is a fresh-install validation, not a production cutover. The immediate objective is to prove that the normal installer really installs and starts the selected MTProxyL engine and its required integration, rather than merely recording provider selection or generating configuration.

## Operator-confirmed starting state

The operator confirmed that the VPS is clean and has no existing deployment to preserve.

Read-only snapshot supplied by the operator:
- Ubuntu kernel: `6.8.0-111-generic`, x86_64.
- No matching systemd units were listed for MTProxyL, HAProxy, Xray, Nginx, Telemt or Remnawave.
- No TCP listeners other than SSH on port 22; no listeners on 80/443.
- `docker ps` returned no containers.
- The initial `/opt/server-deployment` lookup produced no output because the repository had not yet been cloned.

Repository checkout was confirmed on branch `feature/mtproxyl-haproxy-nginx-inspector`. The installer diagnostic path was `/root/server-deployment/lib/config.sh`, while the earlier clone instruction targeted `/opt/server-deployment`; the exact active checkout path must be reconciled before issuing further path-dependent commands. Operator confirmed:
- branch: `feature/mtproxyl-haproxy-nginx-inspector`
- HEAD: `5d86e1f`
- tracking ref: `origin/feature/mtproxyl-haproxy-nginx-inspector`
- working tree: clean
- checkout path: NOT_YET_RECONCILED (`/root/server-deployment` appears in the installer error path; `/opt/server-deployment` was the earlier requested clone destination)

## Checks completed

| Check | Result | Evidence / interpretation |
|---|---|---|
| Clean VPS baseline | CONFIRMED | Operator-provided read-only system, service, listener and Docker snapshot |
| Branch checkout | PASS | Correct branch and expected short commit |
| Working tree | PASS | `git status --short` was empty |
| `manage.sh --help` | PASS | Help rendered; read-only inspection commands are exposed |
| `install.sh --check` | BLOCKED_BY_CONFIGURATION | Preflight stopped at `lib/config.sh:43`: `WEB_DOMAIN: Set WEB_DOMAIN in config/domains.env` |

The preflight result is not evidence of an installer code defect or a successful preflight. It only establishes that the required domain configuration has not yet been supplied. No installation was started.

## Immediate next actions

1. Reconcile the actual repository root (`pwd -P`, `git rev-parse --show-toplevel`) and use that path consistently. Pull the latest branch commit before continuing. The prior diagnostic referenced `/root/server-deployment/lib/config.sh`, so do not assume `/opt/server-deployment` is the active checkout.
2. The authoritative template is `config/domains.env.example`. The interactive wizard in `installer/domain-wizard.sh` requires **five distinct hostnames**: `PANEL_DOMAIN`, `SUBSCRIPTION_DOMAIN`, `SELFSTEAL_DOMAIN`, `SELFMASK_DOMAIN`, and `WEB_DOMAIN`. It builds `REMNAWAVE_SNI_DOMAINS` from the first three plus optional extra Xray SNI names. `HTTP_REDIRECT_DOMAINS` is optional. `SELFMASK_DOMAIN` must be distinct from WEB and all Remnawave SNI names. Use domains controlled by the operator; do not use example.com placeholders for a live install.
3. Ask the operator for those five non-secret hostnames and whether HTTP redirect should remain disabled or use an explicit allowlist / `all`. Never request or print API tokens, passwords, private keys, UUID credentials or other secrets in chat/logs.
4. Review the installer help and preflight path. `--check` runs OS, domain and port checks; it does not install components. The current blocker comes from `require_domains` because `WEB_DOMAIN` is absent.
5. Prepare `config/domains.env` locally only after the operator approves the values; preserve a backup if the file exists, keep permissions root-only (0600), and never commit machine-specific domains or secrets.
6. Re-run `sudo ./install.sh --check` and capture the complete output. Resolve each blocker before starting installation.
6. Before the first mutating installer run, inspect and summarize the selected profile/stages, package/service/Docker changes, firewall changes, public listeners, and rollback path. Obtain explicit operator approval.
7. Run the normal installer once approved. Capture its complete log and verify each expected artifact independently:
   - selected MTProxyL engine release/source and installed executable;
   - generated settings/configuration and ownership/permissions;
   - systemd unit or container definition actually created;
   - service/container state and restart count;
   - process identity and listening sockets;
   - HAProxy integration/provider state;
   - whether MTProxyL is installed, configured, started, and traffic-ready as distinct states.
8. Run the read-only management inspections after installation:
   - `sudo ./manage.sh status --json`
   - `sudo ./manage.sh ingress mtproxyl inspect --json`
   - `sudo ./manage.sh ingress providers inspect --json`
   Record the exact outputs and classify each fact as PASS, BLOCK, or UNKNOWN.
9. Only after install-stage checks pass, plan isolated protocol/runtime acceptance. Do not enable WEB, alter public :80/:443 routing, apply firewall protection, or perform SNI cutover as part of this initial install check.

## Mandatory safety boundaries

- No VPS mutation until the preflight configuration is understood and the operator explicitly approves the install.
- Do not enable WEB or perform public listener/Host reassignment during initial installation acceptance.
- Do not change firewall policy or enable routing protection during this phase.
- Do not restart or stop unrelated services.
- Do not pin MTProxyL to a fixed version; use the repository's supported release-discovery/verification flow.
- Do not impose a verified-installation-only restriction on MTProxyL.
- Keep the PR Draft; do not merge as part of this VPS exercise.
- Static config validity, TCP readiness, PROXY Protocol sender/receiver compatibility, source-IP preservation and real client traffic are separate evidence levels. Never report traffic acceptance PASS from a config test or open TCP port alone.
- A successful installer exit is not sufficient: verify that the MTProxyL binary, service/container and runtime listener really exist.

## Current status

The 2026-12-14 operator-provided baseline and incomplete domain-preflight record above are historical only. They are NOT a current clean-host attestation and must not be used as evidence that the VPS remains unchanged on 2026-12-21.

No VPS installation or runtime acceptance has been performed by this continuation. Do not run a mutating installer step from the historical baseline alone. The five distinct operator-owned hostnames remain required before the install preflight can pass.


## Consolidated readiness checkpoint — 2026-12-21 (current exact-head evidence)

This checkpoint supersedes earlier workstream HEAD and CI tables in this document. It records GitHub repository, source-review and fixture/CI evidence only. It does NOT claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Exact workstream status

| Workstream | PR / exact code HEAD | Exact-head CI and review evidence | Remaining acceptance |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / b7d3584e67990411b2c114f34aef7af4e2d249f0 | Draft, open and unmerged. Push shell 50692650931 PASS; PR shell 50692656411 PASS; PR Remnawave migration fixtures 50692656415 PASS. Both Fast/static and Integration/filesystem passed on push and PR. | Disposable-VM RU/EN install/update/backup/restore/uninstall; native HAProxy and PROXY sender/receiver; Node heartbeat; actual client traffic; explicit public :443 cutover approval. |
| Ownership lifecycle + VM Runner | #35 / d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | Push shell 50689324449 PASS; PR shell 50689329307 PASS; 11 review threads, 0 unresolved. | VM-01…VM-08 remain NOT_RUN. Runner pin: 4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8 / tree 5f3f461eba96efd541d35b921a10354190103a12. Separate user authorization and verified disposable Ubuntu 24.04 VM are still required. |
| Client Whitelist | #36 / 708154cdb12e7249480d4ebd2105948ea337dc65 | Push/PR shell 50687699586 / 50687704853 PASS; push/PR candidate tests 50687699572 / 50687704832 PASS; 0 unresolved threads. | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed. |
| Ownership + Client Whitelist candidate | #39 / 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Push/PR shell 50690462348 / 50690575293 PASS; push/PR candidate tests 50690462323 / 50690575315 PASS; 1 thread, 0 unresolved. | Remains an unmerged candidate on its separate candidate base; it does not replace the Integration branch. |
| Backup / Restore | #32 / d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0 | Push/PR shell 50688628578 / 50688632955 PASS; 0 unresolved threads. | Continue hostile-filesystem, transaction/recovery and rollback acceptance. Production Restore Apply remains hard-disabled and unexposed. |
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

## VPS readiness gate — refreshed 2026-12-21

This is a future acceptance gate, not permission to change the VPS.

### Mandatory order

1. Complete and review the required disposable Ubuntu 24.04 VM acceptance first, including Ownership VM-01…VM-08 via the trusted launcher and the relevant installer/MTProxyL/HAProxy/PROXY runtime scenarios. Keep each result PASS / FAIL / BLOCKED / NOT_RUN; do not infer a PASS from CI.
2. Immediately before a VPS window, capture a new read-only inventory. Record provider instance identity, hostname, distribution/kernel, current checkout absolute path, branch/commit/working-tree state, installed units and container state, process identities, listening sockets, relevant configuration paths and hashes, firewall read-only state, Panel/Node reachability and existing public :443 ownership. Do not assume the VPS remains clean based on the 14 December report.
3. Reconcile the actual repository root using read-only Git inspection; the older report contained a /root/server-deployment versus /opt/server-deployment path mismatch. Confirm the exact approved branch/commit and clean worktree before path-dependent commands.
4. Confirm the five distinct operator-owned hostnames in config/domains.env: PANEL_DOMAIN, SUBSCRIPTION_DOMAIN, SELFSTEAL_DOMAIN, SELFMASK_DOMAIN, WEB_DOMAIN. Confirm whether HTTP redirect remains disabled or has an explicit allowlist. Do not fabricate placeholder production domains.
5. Obtain a fresh provider snapshot or equivalent verified backup. Record snapshot ID/time and prove the provider rollback/recovery path is available. If this cannot be verified, stop before mutation.
6. Prepare a step-by-step change list naming every file, service, container, API object, listener and firewall surface that could change. Include preconditions, post-change read-back, failure criteria and exact rollback commands. Obtain an explicit maintenance window and final operator go/no-go before any mutating action.
7. Keep this initial VPS acceptance separate from final public ingress cutover. Do not enable WEB, alter public :80/:443 routing, apply Server Guard/nftables protection, change Panel Hosts, or enable PROXY sending during the clean-install stage unless each separate gate is passed and separately approved.

### Hard safety invariants

- Keep XRAY_SEND_PROXY=0 throughout the initial VPS acceptance.
- Keep the existing public :443 listener and Remnawave Hosts unchanged until a separately reviewed cutover gate.
- Do not stop/restart unrelated services or run uninstall/purge/recursive cleanup during this acceptance.
- No live Config Profile/Host mutation, firewall update or public port rebind is part of read-only preflight.
- A failed preflight means STOP and reconcile configuration; it is not permission to improvise changes.
- If the live host inventory differs from the disposable-VM rehearsal assumptions, stop and update the plan before proceeding.

**Status at refresh:** VPS mutation NOT_RUN; current live host baseline NOT_REVALIDATED; fresh provider snapshot NOT_VERIFIED; maintenance window NOT_SCHEDULED; no VPS go/no-go has been given.
