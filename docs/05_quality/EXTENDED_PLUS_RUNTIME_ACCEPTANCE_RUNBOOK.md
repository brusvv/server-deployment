# Extended+ Runtime Acceptance Runbook

## 1. Purpose and acceptance boundary

This runbook is for an **already installed** single-server **remnawave-extended-plus**
deployment. It is not an installation guide. Re-running install.sh, the
upstream Remnawave installer, or the full Extended+ orchestration module is not
part of this acceptance process.

The process separates five claims:

1. **Installer acceptance** — intended application/dependency artifacts and
   immutable image/source pins were read back.
2. **Runtime acceptance** — Panel, Node, Nginx and Xray are healthy and stable.
3. **Security acceptance** — protection components have explicit ownership,
   correct scope, backups, read-back and rollback evidence.
4. **Network/traffic acceptance** — a real client establishes a session and
   verified traffic follows the intended policy over IPv4 and IPv6 separately.
5. **Reboot/recovery acceptance** — persistence and recovery survive a separately
   approved reboot or fault-injection test.

CI success is not runtime evidence. A successful Preview is not an Apply. A
successful Apply is not proof of traffic behavior. A file existing on disk is
not proof that the running Node or client uses it.

**No overall Extended+ PASS is permitted while a required phase is NOT_RUN,
BLOCKED, NOT_READY, or FAIL.** Optional features with their flags OFF are
SKIPPED, not failures and not hidden PASS results.

## 2. Scope and invariants

Target topology: one foreign server running Remnawave Panel and its local
RemnaNode. Preserve these invariants throughout:

- Preserve the existing public Xray listener on **\*:443**. No acceptance step
  moves, replaces, or restarts it.
- Do not rerun installation or recreate containers/volumes.
- Do not replace config/domains.env, config/services.env, or config/ports.env.
- Do not delete, regenerate or overwrite /etc/nftables.d/ru.zone.
- Do not enable UFW or edit SSH configuration as part of this runbook.
- Do not run Client Whitelist Apply, Xray Server Guard Apply, nftables Guard
  Apply or Restore Apply without separate explicit owner approval.
- Do not reboot during baseline, Preview or ordinary runtime tests.
- Do not use nft flush ruleset, docker compose down, volume cleanup, or
  manual Panel Config Profile replacement as a rollback shortcut.
- Keep secrets out of evidence: no .env dumps, Docker Config.Env, API-token
  values, passwords, private keys, subscription URLs containing credentials,
  or full client configs.

### Optional proxy/SNI stack

MTProxyL and its embedded HAProxy are optional features. When their feature
flags are OFF and their services are absent, record them as SKIPPED.
Their absence does not invalidate the already running Panel/Node product path.

A missing 127.0.0.1:1443 Xray inbound blocks only the optional SNI/bootstrap
path that specifically depends on that inbound. It is not, by itself, a failure
of Panel health, Node connectivity, or the existing public *:443 listener.
Do not create that inbound or alter public :443 during this acceptance
exercise. First establish which optional flags are actually enabled.

## 3. Status vocabulary

| Status | Meaning |
|---|---|
| PASS | The exact acceptance assertion was tested and required evidence was captured. |
| FAIL | The test ran and the expected behavior was disproved. |
| BLOCKED | A prerequisite, safety condition or required authorization is absent. |
| NOT_READY | The component is expected but its required state is not present. |
| SKIPPED | The feature is explicitly optional and disabled. |
| NOT_RUN | No valid test has yet been performed. |

CAPTURED and UNAVAILABLE in evidence.json describe evidence collection
only. They are not acceptance statuses.

## 4. Phase 0 — read-only baseline

### 4.1 Capture

Run from the installed repository on the VPS only when the owner authorizes
read-only evidence collection:

~~~bash
sudo env SSH_CONNECTION="${SSH_CONNECTION:-}" \
  python3 /opt/server-deployment/scripts/extended_plus_runtime_evidence.py \
  --phase baseline
~~~

The collector writes a new private directory below
/root/server-deployment-evidence/. It refuses to overwrite an existing
directory. Expected permissions are directory 0700 and files 0600.

The collector records:

- Ubuntu release and kernel; CPU count; RAM, swap and disk usage for root,
  Docker storage and project/state paths.
- Docker CLI/daemon/Compose versions and daemon state.
- All six expected Remnawave containers, container state, health, restart
  counts, image IDs, configured image names and per-image RepoDigests.
- Nginx syntax test and Xray binary version, when the relevant containers are
  available.
- TCP/UDP and Unix listeners, IP addresses, separate IPv4/IPv6 route tables
  and policy-routing rules, Docker network IDs/subnets/gateways/attachments,
  SSH service state and current SSH_CONNECTION tuple when launched inside SSH.
- UFW status and the complete nftables ruleset.
- Relevant systemd unit/service state.
- Safe Config Profile name/UUID pairs and Node connection flags from read-only
  Panel API GET requests when existing token scopes permit. The existing API
  token is read in memory only for those GET requests; token values and profile
  bodies are never serialized. If a scope is absent, the observation is
  unavailable and no token migration or scope expansion is attempted.
- Extended+ protection status, journal summary, RU-zone metadata/hash and
  domain file metadata/hash. The domain file contents are never stored.
- Profile acceptance output and an HTTPS probe for the configured Panel host.
- Subscription Page liveness and end-to-end availability are separate claims.
  The upstream app has a loopback-only `/internal/health` route, but it proves
  process liveness only; it is not a public readiness endpoint and does not
  prove that the Panel can serve a particular subscription. There is no
  pathless public health route in the current upstream controller. Therefore
  the collector does not request `/` on the Subscription host.
- End-to-end Subscription Page probing uses a real active canary subscription
  path (`/<shortUuid>`, `/<shortUuid>/<clientType>`, or the equivalent path
  with the configured `CUSTOM_SUB_PREFIX`). Supply it via a hidden
  prompt or a private one-line route file; only an opaque route category,
  HTTP status, response-presence result and elapsed time are recorded. The route,
  short UUID and full URL are never written to evidence.

The collector does not install packages, edit configuration, execute
systemctl start/stop/restart, write to Panel, touch firewall rules, run
protection Apply, or reboot. Its only filesystem writes are the new evidence
directory and its files.

Verify checksums before reviewing:

~~~bash
cd /root/server-deployment-evidence/<captured-directory>
sha256sum -c SHA256SUMS
~~~

Keep the original bundle private. It can contain public IPs, hostnames,
listener owners, profile UUIDs, routes and firewall policy. Redact those values
before sharing the evidence with another party.

To perform the end-to-end Subscription Page probe, use one of the following
safe input methods. The route must belong to an active canary user; do not use
an arbitrary path such as `/`, `/health`, or `/metrics`:

~~~bash
# Hidden input: the terminal does not echo the short-UUID path.
sudo python3 /opt/server-deployment/scripts/extended_plus_runtime_evidence.py \
  --phase baseline --prompt-subscription-route

# Or read one line from a root-owned 0600 file containing only /<shortUuid>.
sudo install -m 0600 /dev/null /root/subscription-canary.route
sudoedit /root/subscription-canary.route
sudo python3 /opt/server-deployment/scripts/extended_plus_runtime_evidence.py \
  --phase baseline --subscription-route-file /root/subscription-canary.route
~~~

Without a canary route the collector remains fully read-only and records
`SUBSCRIPTION_DOMAIN` as `NOT_RUN`, not `UNAVAILABLE`. It never stores the
route file contents, short UUID, request URL, response body, or curl stderr.
The route file must be a regular non-symlink file owned by the invoking user
with no group/other permissions.

### 4.2 Baseline preservation

Preserve this baseline bundle and the source files/backups it references.
Capture a second baseline after each phase that changes state. Never treat a
later capture as a replacement for the pre-Apply baseline.

### 4.3 Baseline assertions

Establish, do not assume:

- all six expected containers exist and are running;
- remnawave-db, remnawave-redis, and remnawave report healthy;
- no unexplained restart-count increase occurs during observation;
- image IDs and RepoDigests match intended pinned images;
- Nginx syntax test succeeds;
- Xray is healthy and public *:443 remains owned by the expected process;
- Panel and Subscription HTTPS probes produce the expected application
  response (a generic TCP connect is not sufficient);
- SSH remains reachable on the recorded port and current session;
- UFW and nftables state are understood before any firewall action;
- RU-zone metadata matches the previously validated snapshot;
- journal and protection status are read without changing them.

Any missing observation is NOT_RUN or NOT_READY, not PASS.

## 5. Phase 1 — component prerequisite matrix

Before a component is prepared or applied, record its prerequisite, actual
state, required state, status, reason and safe next action.

| Component | Prerequisite | Required evidence before Apply |
|---|---|---|
| Remnawave Panel/Node | Existing six-container installation | Health, stable restart counts, RepoDigests, external Panel/Subscription probes and Node online status |
| MTProxyL/HAProxy | Optional feature flag enabled | Official release/tag/commit/asset pin, binary SHA-256, architecture and SNI topology Preview; otherwise SKIPPED |
| Client Whitelist | Local manifest, configured provider and pinned DLC commit | DLC checkout, deterministic artifact, artifact/sidecar fingerprints, template selectors, token scope, backup plan and Preview |
| Xray Server Guard | Correct local Config Profile and API credentials | Profile UUID, local Node association, source/RU-zone validation, preserved inbound inventory, backup and Preview |
| nftables Guard | Validated RU-zone and a recovery path independent of SSH | Complete ruleset baseline, Docker-chain analysis, policy/hook analysis, IPv4/IPv6 scope, backup/rollback plan and Preview |

### 5.1 Source selection is a two-part contract

The intended current configuration is:

- generation_source=local: installed repository copy is the input
  manifest/source for whitelist generation.
- source_provider=v2fly: v2fly Domain List Community is the data provider
  selected by that manifest.
- DLC checkout is pinned by the manifest commit.

These are not contradictory settings. Do not switch to GitHub generation
source, RoscomVPN, or a custom provider merely to obtain a PASS status. Any
source-selection change is a separate configuration mutation with its own
Preview, confirmation and rollback.

### 5.2 RU-zone is an input, not a firewall state

The existing /etc/nftables.d/ru.zone must remain in place. Check its
SHA-256, line count and validation result. Do not rerun prepare_ru_zone()
during this acceptance process. A validated RU-zone file does not mean the
Xray or nftables Guard has been applied.

## 6. Phase 2 — Client Whitelist lifecycle

Keep the following stages separate.

### 6.1 Source preparation

Read-only review first:

~~~bash
cd /opt/server-deployment
sudo python3 lib/routing/protection_manager.py generation-source-show
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/protection_manager.py status \
  --ru-zone /etc/nftables.d/ru.zone
~~~

Expected policy: local generation source, v2fly provider, exact manifest-pinned
DLC commit, existing RU-zone unchanged.

DLC preparation is a local filesystem mutation, even though it does not alter
Panel templates or firewall rules. It requires separate owner approval. The
canonical CLI action is:

~~~bash
sudo python3 lib/routing/protection_manager.py prepare-dlc-action \
  --ru-zone /etc/nftables.d/ru.zone
~~~

This command is TTY-only and presents an action plan before prompting. Do not
substitute obsolete prepare-dlc. Do not invoke the whole
modules/12-routing-protection.sh stage for partial preparation: that
orchestration continues from preparation to the three Apply operations.

### 6.2 Artifact generation

After checkout validation, inspect source Preview:

~~~bash
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone
~~~

Artifact generation writes a local file and is also a state mutation. Only after
approval, generate it to a new candidate path rather than overwriting the
current artifact:

~~~bash
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone \
  --output /var/lib/server-deployment/routing/generated/client-whitelist.candidate.txt
~~~

Before publication, require:

- exact source manifest and pinned DLC commit are recorded;
- RU-zone fingerprint is recorded;
- output path is a regular non-symlink file with restrictive ownership/mode;
- artifact and sidecar fingerprints are recorded;
- domain/CIDR counts are within expected policy bounds;
- a second isolated generation from the same immutable inputs produces the
  same bytes and SHA-256;
- current active artifact and sidecar have before-image backups;
- rollback restores the exact pair and refuses third-party drift.

Do not publish the candidate just because it has been generated.

### 6.3 Preview and Apply

Run the local Client Whitelist plan Preview and review its input,
artifact, selector, backup and rollback details:

~~~bash
sudo python3 lib/routing/client_protection.py install-preview \
  --expanded-list /var/lib/server-deployment/routing/generated/client-whitelist.candidate.txt
~~~

Then preview the Panel template targets and the two server-side guards:

~~~bash
sudo python3 lib/routing/protection_manager.py client-templates-preview \
  --output /var/lib/server-deployment/routing/generated/client-whitelist.candidate.txt
sudo python3 lib/routing/server_guard.py preview \
  --profile-name "<LOCAL_NODE_CONFIG_PROFILE_NAME>" \
  --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/nft_guard.py preview \
  --ru-zone /etc/nftables.d/ru.zone
~~~

Review all five intended Subscription Templates, current/target fingerprints,
selectors, ownership, the whole Config Profile diff, host-wide nftables hooks
and the backup/read-back plan. These are Preview commands; they must not PATCH
Panel or apply firewall rules.

Client Whitelist Apply is a separate operation that modifies Panel
Subscription Templates. It is not part of this runbook's automatic execution.
It requires separate explicit owner approval, an existing backup, typed
confirmation, and a recorded action/journal result.

### 6.4 Runtime validation

After an approved Apply, prove the running product consumes the new templates:

- obtain a fresh subscription for a controlled test client;
- compare generated routing/domain rules to the applied artifact fingerprint;
- connect with that client and generate controlled traffic to destinations
  inside and outside the whitelist;
- capture client-side route/egress evidence and server-side counters/logs;
- confirm intended destinations follow the required path and control
  destinations retain expected behavior;
- verify an unrelated client/template is not unintentionally changed.

An artifact on disk or a successful Panel PATCH is not runtime PASS.

### 6.5 Rollback

Rollback only through the transaction's ownership/fingerprint-aware recovery
path. Confirm the live artifact and sidecar still equal an allowed journaled
before/after image before writing. If either has third-party drift, stop and
mark RECOVERY_REQUIRED; do not overwrite that drift. Verify Panel template
read-back after rollback and re-run controlled traffic tests.

## 7. Phase 3 — Xray Server Guard

### 7.1 Profile identity

Select the Config Profile used by the RemnaNode on **this VPS**, not a profile
for another node/server. Record both name and stable UUID. Names are not
unique. Verify the Panel API credential is present and has the required
Config Profile list/get/update scopes without displaying its value.

The existing public inbound on *:443 is a protected invariant. Record
listener owner, inbound identifiers and ports before Preview and compare
after any approved Apply.

### 7.2 Source and Preview

Require:

- server_guard_source=PASS;
- validated RU-zone file/fingerprint;
- correct local Config Profile UUID and local Node association;
- successful read-only profile fetch;
- expected inbound list and loopback/public listener inventory;
- exact proposed changes and backup/CAS rollback plan;
- SSH and Panel access baselines.

Preview the whole selected Config Profile. Server Guard changes apply to the
entire selected profile, not to one inbound. Review the rendered result for
unexpected changes to *:443, inbound IDs, listen addresses, ports, clients,
Reality/TLS settings or unrelated outbounds.

### 7.3 Apply and runtime validation

Xray Server Guard Apply is a separate Panel Config Profile mutation. It
requires separate owner approval and manager explicit confirmation. After
Apply, read the profile back from Panel and prove:

- returned UUID is the intended UUID;
- unrelated inbounds are structurally equivalent where not intended to change;
- public *:443 remains in place and owned by the expected process;
- local Xray/RemnaNode reloads the intended profile and remains healthy;
- Panel and SSH access remain available;
- a real client session and traffic test succeed.

If the live Config Profile has drifted from Preview baseline and journaled
after-image, stop. Do not patch over that drift.

## 8. Phase 4 — nftables Guard

nftables Guard is host-wide. It is not limited to Xray or MTProxyL. It affects
new IPv4 OUTPUT/FORWARD traffic and the current implementation does not manage
IPv6. That distinction must remain explicit in the acceptance report.

### 8.1 Mandatory pre-Apply review

Capture and review:

- complete nft list ruleset baseline, all tables/chains/hooks/priorities;
- IPv4 and IPv6 addresses, route tables and policy-routing rules, independently;
- Docker network bridge IDs, driver/scope, subnets, gateways and attachments;
- INPUT, OUTPUT and FORWARD chain policies;
- Docker DOCKER, DOCKER-USER, bridge, NAT and forwarding chains;
- DNS and resolver behavior;
- current SSH session, port and process owner;
- Panel/Subscription/Node ports and container network paths;
- RU-zone hash and ALLOW/BLOCK policy;
- exact nftables Guard table, rules file and interface hook preview;
- backup path, owner, mode and verified rollback procedure;
- an independent provider console/out-of-band recovery path.

If the only recovery path is the same SSH connection that the new OUTPUT/FORWARD
rules could block, the component is BLOCKED. An SSH session is not an
out-of-band recovery channel.

### 8.2 Preview, Apply and verification

Run nftables-guard-preview and inspect the rendered policy. Do not apply a
host-wide policy while Docker chains or existing firewall hooks are unexplained.

nftables Guard Apply is a separate firewall mutation requiring separate owner
approval. After Apply:

- verify exact ownership of the Guard table and persistent files;
- read back the active ruleset and hook;
- verify existing INPUT behavior and SSH session preservation;
- verify Docker DNS, bridge networking, container egress and published ports;
- verify Panel/Subscription/Node health and controlled egress;
- test IPv4 and IPv6 separately;
- prove no unexpected DROP affects SSH, DNS, Panel, Node, Docker or required
  outbound connections.

Do not claim IPv6 protection: current nftables Guard reports IPv6 as
not managed. IPv6 behavior must be independently tested and reported as its
own status.

### 8.3 Rollback

Use nftables Guard's owned backup and exact rollback/recovery path. Never
use nft flush ruleset as rollback: that can remove Docker and unrelated host
rules. If ownership, ruleset fingerprint or persistent hook differs from the
journaled transaction, stop and require manual recovery through provider
console. Preserve baseline ruleset evidence.

## 9. Phase 5 — runtime and traffic acceptance

These checks require a controlled test client and actual traffic. The collector
does not run them automatically.

| Assertion | Expected result | Required evidence |
|---|---|---|
| Panel external access | HTTPS endpoint returns expected application response and certificate is valid | Probe result, certificate details and client-side request |
| Subscription external access | Intended subscription endpoint responds and a fresh test subscription is retrieved | HTTP result plus redacted subscription comparison/fingerprint |
| Node connected | Local Node is shown Online/Connected by Panel and the core reports healthy | Panel node status and local container/core health at the same timestamp |
| Xray core healthy | Core version/process active; no crash/restart loop | Node logs, container health, restart counts and xray version |
| Client connection | Controlled client establishes a session | Client log plus corresponding server-side evidence |
| Client traffic | Controlled request receives expected response through intended egress | Client-side route/egress observation and server-side counters |
| Client Whitelist effective | Included and excluded control destinations follow intended routes | Subscription fingerprint, route decision and controlled traffic |
| RU-zone policy effective | Controlled RU/non-RU destination tests match approved policy | Exact address used, resolver result, route and packet evidence |
| Xray Guard preserves access | *:443, Panel and local Node remain healthy | Before/after profile UUID, inbound inventory, listener owner, client session |
| nftables preserves SSH/Docker | SSH and container networking continue to work | Existing SSH session, new approved test session, nft counters, Docker probes |
| IPv4 | Required client and management flows succeed | Explicit IPv4 connection tests |
| IPv6 | Required IPv6 flows succeed or are explicitly unsupported/disabled | Explicit AAAA and IPv6 connection tests; do not infer from IPv4 |
| No critical new errors | No new fatal/repeated errors or unexpected restarts | Before/after log window and restart counters |

Use positive and negative controls. A single successful website request
does not prove a routing policy. For each controlled destination, record its
class, address family, expected route, actual route and evidence source.

## 10. Phase 6 — Installer Journal crash/recovery acceptance

Run this subsection on the **disposable Ubuntu 24.04 VM only**, from the
exact code/test checkout that contains the IJ-01 hardening commit
`8c99e769d00f6adf050b2eee83e9d1ff16e48bfa`. Do not run these fault-injection
tests on the production VPS and do not point the tests at
`/var/lib/server-deployment`.

The test suite creates isolated temporary state directories and kills only
processes created by its own fixtures. Run it as an unprivileged test account:

~~~bash
cd /opt/server-deployment
test "$(git rev-parse HEAD)" = "8c99e769d00f6adf050b2eee83e9d1ff16e48bfa"
test -z "$(git status --porcelain)"
sudo -u nobody env PYTHONDONTWRITEBYTECODE=1 python3 tests/installer-execution-journal.py -v
sudo -u nobody env PYTHONDONTWRITEBYTECODE=1 python3 tests/installer-execution-journal-cli.py -v
~~~

Required IJ-01 assertions:

1. A fixture creates an outer run and starts a mutating stage.
2. The owner process creates a child worker and is then killed with SIGKILL.
3. The outer journal reports `RECOVERY_REQUIRED` and the owner as `DEAD`.
4. The child worker is independently observed to remain alive after the owner dies.
5. CLI reconciliation without `--confirm-workers-stopped` is refused.
6. The test stops the child worker, verifies it is no longer executing, and
   only then reconciles with the explicit confirmation and evidence note.
7. Existing stale-owner, PID-reuse, reboot identity, corrupt-state, concurrent
   writer, no-auto-resume and redaction tests continue to pass.

Capture the exact checkout SHA, `/etc/os-release`, kernel, Python version,
both complete test outputs, exit codes and a SHA-256 manifest. Do not include
tokens, passwords, private keys, full subscription URLs or live journal
contents. This test proves the CLI guard and the fixture's process behavior;
it does not establish automatic tracking of arbitrary daemonized descendants.

If the fixture fails, preserve its sanitized output and mark IJ-01 FAIL or
BLOCKED as appropriate. Do not bypass the guard or manually edit the test
journal to obtain PASS.

Before any manual reconciliation of a real interrupted disposable run,
inspect the process tree for the interrupted stage, stop/contain surviving
workers, inspect every linked child journal and verify live effects. Then
supply `--confirm-workers-stopped` together with the evidence-backed stage
decisions. The flag is an operator attestation, not a machine proof.

## 11. Phase 7 — reboot and recovery

Reboot acceptance is a separate owner-approved operation. Do not reboot as
part of initial validation or while any component is IN_PROGRESS or
RECOVERY_REQUIRED.

Before reboot approval:

- save the complete baseline and all component before/after fingerprints;
- verify all transactions are terminal and the journal has no unresolved run;
- prove access to provider console/OOB recovery;
- verify Docker restart policies and intended systemd unit dependencies;
- verify nftables persistence files/hooks and ownership;
- document exact recovery steps and who can execute them.

After approval, reboot once and repeat Phase 0 plus client connection, traffic,
SSH, Docker, Panel, Node, IPv4 and IPv6 tests. Reboot persistence is PASS only
when intended policy and runtime behavior are re-read after reboot.

## 12. Phase 8 — final acceptance report

Report these statuses independently:

| Acceptance domain | PASS condition |
|---|---|
| Installer Acceptance | Installed artifacts/images are intended pins; no install rerun is needed or implied |
| Runtime Acceptance | Panel, local Node, Nginx and Xray are healthy and stable |
| Security Acceptance | Client Whitelist, Server Guard and nftables have approved ownership, backups, read-back and recovery evidence; optional components are SKIPPED only when flags are OFF |
| Network/Traffic Acceptance | Controlled real-client tests pass for each required policy and address family |
| Reboot/Recovery Acceptance | Separately approved persistence/recovery test passes |
| Overall Extended+ Readiness | Every required domain is PASS; optional disabled features are SKIPPED; no required assertion remains NOT_RUN/BLOCKED/NOT_READY/FAIL |

No status is inferred from CI, generated files, Preview output or installer exit
codes alone.

## 13. Safe diagnostic for a future "=====: command not found"

The source of the historical line has not been proven from the repository
snapshot. Do not rerun the full installer or routing orchestration to
reproduce it. Do not enable set -x: xtrace can expose expanded credentials.

For a **single explicitly read-only shell command** whose failure must be
located, wrap that command with this trap. It prints the source file, line,
literal Bash command text and exit status; it does not dump environment
variables or shell expansion results:

~~~bash
sudo bash -c '
set -Eeuo pipefail
trap '\''rc=$?; printf "ERR source=%s line=%s status=%s command=%q\n" \
  "$BASH_SOURCE" "$LINENO" "$rc" "$BASH_COMMAND" >&2'\'' ERR
python3 /opt/server-deployment/lib/routing/protection_manager.py status \
  --ru-zone /etc/nftables.d/ru.zone
'
~~~

This diagnostic only isolates errors in the read-only status command. It does
not recreate the historical line unless that line is in the command path
being executed. To prove the historical source, retain the original terminal
output from the first line before the failed stage through the last line after
it, with secrets redacted; include the command used to start the stage. Do not
send .env files, API state files, tokens, private keys or full client configs.

## 14. Rollback reference and stop conditions

For any approved mutation, keep the exact pre-Apply baseline, immutable
candidate fingerprint, action plan, backup location, journal record and
read-back result together.

Stop and mark BLOCKED/RECOVERY_REQUIRED when:

- a resource is not owned by the expected manager;
- live bytes differ from both known before- and after-images;
- a Config Profile UUID/Node association is ambiguous;
- current *:443, SSH, Docker chains or host firewall hooks are not understood;
- rollback depends on the network path the operation may disable;
- a later component fails after an earlier component was successfully applied;
- any backup is missing, corrupt or not readable before mutation.

Do not blindly restore a backup over operator changes. Use the component's
fingerprint/CAS-aware transaction recovery; otherwise recover manually through
the out-of-band console and preserve original evidence.

Restore Apply remains disabled until its separate design, fault-injection,
hard-reset and independent security acceptance gates are satisfied.
