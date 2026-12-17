# Clean VPS installation acceptance — handoff

Date: 2026-12-14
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

**Next action: reconcile checkout path and collect the five distinct operator-owned hostnames; then prepare `config/domains.env` and rerun preflight.**

Installation, MTProxyL runtime acceptance, HAProxy handover, PROXY Protocol end-to-end acceptance, WEB/Selfmask, ACME and public SNI cutover are all **NOT_RUN** on this clean VPS.
